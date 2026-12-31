"""Invoice tools for Dolibarr MCP Server."""

from typing import List, Optional

from fastmcp import FastMCP
from pydantic import Field

from ..dates import date_to_timestamp
from ..dolibarr_client import DolibarrClient
from ..models import InvoiceResult, InvoiceLine


def _require_client() -> DolibarrClient:
    from ..state import get_client
    return get_client()


# Dolibarr bank account types (Account::TYPE_*, REST field "type"): 0 savings, 1 current, 2 cash.
ACCOUNT_TYPE_CASH = 2
ACCOUNT_TYPE_NAMES = {0: "savings", 1: "current", 2: "cash"}
# Payment mode code for cash ("Bar" / "Liquide"); a cash account only accepts this mode.
CASH_MODE_CODE = "LIQ"


def _account_type(account: dict) -> Optional[int]:
    """Account type, or None if the response does not say (never guessed)."""
    value = account.get("type", account.get("courant"))
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _account_is_open(account: dict) -> bool:
    value = account.get("clos", account.get("status"))
    try:
        return int(value) == 0
    except (TypeError, ValueError):
        return True


def _describe_accounts(accounts: list) -> str:
    return "\n".join(
        f"  - ID {a['id']}: {a.get('label', a.get('ref', '?'))} "
        f"({ACCOUNT_TYPE_NAMES.get(_account_type(a), 'unknown')})"
        for a in accounts
    )


def _resolve_account_id(accounts: list, is_cash: bool) -> int:
    """Pick the bank account for a payment from the payment mode (never guess).

    Cash payments go to the only open cash account, all other modes to the only
    open non-cash account. With a single open account overall it is used as is,
    except a non-cash payment on a cash account (Dolibarr rejects that).
    """
    open_accounts = [a for a in accounts if _account_is_open(a)]
    if not open_accounts:
        raise ValueError("No open bank account configured in Dolibarr")

    if len(open_accounts) == 1:
        only = open_accounts[0]
        if not is_cash and _account_type(only) == ACCOUNT_TYPE_CASH:
            raise ValueError(
                f"The only open account (ID {only['id']}) is a cash account, which accepts "
                "cash payments only. Use payment mode LIQ or specify another account_id."
            )
        return int(only["id"])

    matching = [
        a for a in open_accounts
        if _account_type(a) is not None and (_account_type(a) == ACCOUNT_TYPE_CASH) == is_cash
    ]
    if len(matching) == 1:
        return int(matching[0]["id"])

    kind = "cash" if is_cash else "non-cash"
    found = "none" if not matching else str(len(matching))
    raise ValueError(
        f"Cannot derive the account: {found} open {kind} account(s) for this payment mode, "
        f"please specify account_id. Open accounts:\n" + _describe_accounts(open_accounts)
    )


def register_invoice_tools(mcp: FastMCP) -> None:
    """Register all invoice-related tools."""
    
    @mcp.tool()
    async def create_invoice(
        customer_id: int = Field(..., description="Customer ID (socid)"),
        date: str = Field(..., description="Invoice date (YYYY-MM-DD)"),
        lines: Optional[List[InvoiceLine]] = Field(None, description="Invoice lines"),
        project_id: Optional[int] = Field(None, description="Project ID"),
        payment_mode_id: Optional[int] = Field(None, description="Payment mode ID"),
        cond_reglement_code: Optional[str] = Field(None, description="Payment terms code (e.g. '30D', '30DENDMONTH', 'RECEP'). Resolved to cond_reglement_id via dictionary."),
        note_public: Optional[str] = Field(None, description="Public note (visible on PDF)"),
        note_private: Optional[str] = Field(None, description="Private note (internal only)")
    ) -> int:
        """Create a new invoice (draft). Returns the new invoice ID."""
        client = _require_client()

        # 1. Create invoice header
        payload = {
            "socid": customer_id,
            "date": date_to_timestamp(date),
            "type": 0,  # Standard invoice
            "statut": 0  # Draft
        }

        if project_id:
            payload["fk_project"] = project_id
        if payment_mode_id:
            payload["mode_reglement_id"] = payment_mode_id
        if cond_reglement_code:
            terms = await client.get_payment_terms()
            match = next((t for t in terms if t.get("code") == cond_reglement_code), None)
            if match:
                payload["cond_reglement_id"] = int(match["id"])
            else:
                codes = [t.get("code") for t in terms]
                raise ValueError(f"Unknown payment terms code '{cond_reglement_code}'. Available: {codes}")
        if note_public is not None:
            payload["note_public"] = note_public
        if note_private is not None:
            payload["note_private"] = note_private

        invoice_id = await client.create_invoice(payload)

        # 2. Add lines individually
        if lines:
            try:
                for line in lines:
                    line_data = line.model_dump(exclude_none=True)
                    # Decimal → str for JSON serialization
                    for key in ("subprice", "qty", "tva_tx"):
                        if key in line_data:
                            line_data[key] = str(line_data[key])
                    await client.add_invoice_line(invoice_id, line_data)
            except Exception:
                # Rollback: delete the invoice if line addition fails
                await client.delete_invoice(invoice_id)
                raise

        return invoice_id

    @mcp.tool()
    async def add_invoice_line(
        invoice_id: int = Field(..., description="Invoice ID"),
        description: str = Field(..., description="Line description"),
        unit_price: float = Field(..., description="Unit price (net)"),
        quantity: float = Field(..., description="Quantity"),
        vat_rate: float = Field(20.0, description="VAT rate (%)"),
        product_id: Optional[int] = Field(None, description="Product ID (optional)")
    ) -> int:
        """Add a line to an invoice. Returns the created line ID."""
        client = _require_client()
        
        line_data = {
            "desc": description,
            "subprice": str(unit_price),
            "qty": str(quantity),
            "tva_tx": str(vat_rate)
        }
        
        if product_id:
            line_data["fk_product"] = product_id
            
        result = await client.add_invoice_line(invoice_id, line_data)
        # Dolibarr returns int (line_id) or dict with id
        if isinstance(result, (int, str)):
            return int(result)
        if isinstance(result, dict):
            return int(result.get("id", 0))
        return 0

    @mcp.tool()
    async def get_invoices(
        limit: int = Field(100, ge=1, le=100, description="Maximum number of invoices"),
        page: int = Field(0, ge=0, description="Page number (starts at 0)"),
        status: Optional[str] = Field(None, description="Filter by status (draft, unpaid, paid)")
    ) -> List[InvoiceResult]:
        """Get a paginated list of invoices."""
        client = _require_client()

        result = await client.get_invoices(limit=limit, page=page, status=status)
        return [InvoiceResult(**item) for item in result]

    STATUS_MAP = {
        "draft": 0,
        "unpaid": 1,
        "paid": 2,
        "abandoned": 3,
    }

    @mcp.tool()
    async def search_invoices(
        customer_id: Optional[int] = Field(None, description="Filter by customer ID"),
        status: Optional[str] = Field(None, description="Filter by status (draft, unpaid, paid, abandoned)"),
        limit: int = Field(20, ge=1, le=100, description="Maximum number of results"),
    ) -> List[InvoiceResult]:
        """Search invoices with server-side filtering.

        Uses Dolibarr Universal Search Filter (USF) syntax.
        Can combine both customer_id and status filters."""
        client = _require_client()

        filters = []
        if customer_id is not None:
            filters.append(f"(t.fk_soc:=:{customer_id})")
        if status and status in STATUS_MAP:
            filters.append(f"(t.fk_statut:=:{STATUS_MAP[status]})")
        sqlfilters = " and ".join(filters) if filters else ""

        result = await client.search_invoices(sqlfilters=sqlfilters, limit=limit)
        return [InvoiceResult(**item) for item in result]

    @mcp.tool()
    async def get_invoice_by_id(
        invoice_id: int = Field(..., description="Invoice ID")
    ) -> InvoiceResult:
        """Get details of a specific invoice."""
        client = _require_client()
            
        result = await client.get_invoice_by_id(invoice_id)
        return InvoiceResult(**result)

    @mcp.tool()
    async def update_invoice(
        invoice_id: int = Field(..., description="Invoice ID to update"),
        date: Optional[str] = Field(None, description="Invoice date (YYYY-MM-DD)"),
        payment_mode_id: Optional[int] = Field(None, description="Payment mode ID"),
        cond_reglement_code: Optional[str] = Field(None, description="Payment terms code (e.g. '30D', '30DENDMONTH', 'RECEP'). Resolved to cond_reglement_id via dictionary."),
        note_public: Optional[str] = Field(None, description="Public note (visible on PDF)"),
        note_private: Optional[str] = Field(None, description="Private note (internal only)")
    ) -> int:
        """Update an existing invoice (draft only).

        A new date or new payment terms also set the due date again (invoice
        date plus payment terms), as in the Dolibarr web interface.
        """
        client = _require_client()

        # Dolibarr applies the fields in payload order and calculates the due date
        # only when it reaches cond_reglement_id, from the date and the terms code
        # known by then. So: date first, then the code, then the ID.
        payload = {}
        if date:
            payload["date"] = date_to_timestamp(date)
        if payment_mode_id:
            payload["mode_reglement_id"] = payment_mode_id
        if cond_reglement_code is not None:
            terms = await client.get_payment_terms()
            match = next((t for t in terms if t.get("code") == cond_reglement_code), None)
            if match:
                payload["cond_reglement_code"] = cond_reglement_code
                payload["cond_reglement_id"] = int(match["id"])
            else:
                codes = [t.get("code") for t in terms]
                raise ValueError(f"Unknown payment terms code '{cond_reglement_code}'. Available: {codes}")
        elif date:
            invoice = await client.get_invoice_by_id(invoice_id)
            payload["cond_reglement_id"] = int(invoice["cond_reglement_id"] or 0)
        if note_public is not None:
            payload["note_public"] = note_public
        if note_private is not None:
            payload["note_private"] = note_private

        if not payload:
            return invoice_id

        # Dolibarr answers with the whole invoice, the tool returns the ID.
        await client.update_invoice(invoice_id, payload)
        return invoice_id

    @mcp.tool()
    async def validate_invoice(
        invoice_id: int = Field(..., description="Invoice ID to validate")
    ) -> InvoiceResult:
        """Validate a draft invoice.

        Returns the updated invoice details after validation.
        """
        client = _require_client()
        await client.validate_invoice(invoice_id)
        result = await client.get_invoice_by_id(invoice_id)
        return InvoiceResult(**result)

    @mcp.tool()
    async def set_invoice_to_draft(
        invoice_id: int = Field(..., description="Invoice ID to set back to draft")
    ) -> InvoiceResult:
        """Set a validated invoice back to draft status.

        After setting to draft, you can update/delete lines and re-validate.
        """
        client = _require_client()
        await client.set_invoice_to_draft(invoice_id)
        result = await client.get_invoice_by_id(invoice_id)
        return InvoiceResult(**result)

    @mcp.tool()
    async def add_payment_to_invoice(
        invoice_id: int = Field(..., description="Invoice ID"),
        date: str = Field(..., description="Payment date (YYYY-MM-DD)"),
        amount: Optional[float] = Field(None, description="Payment amount. Omit to pay the full remaining amount; set for a partial payment (invoice stays open with the reduced remainder)."),
        payment_mode_id: Optional[int] = Field(None, description="Payment mode ID. Auto-resolved to wire transfer (VIR) if omitted. Use the cash mode (LIQ) for cash payments."),
        account_id: Optional[int] = Field(None, description="Bank account ID. If omitted it is derived from the payment mode: cash (LIQ) to the only open cash account, any other mode to the only open non-cash account. Aborts with the list of accounts if ambiguous."),
        num_payment: Optional[str] = Field(None, description="Payment reference number"),
        comment: Optional[str] = Field(None, description="Comment stored on the payment record"),
        close_paid: bool = Field(True, description="Close invoice as paid if fully paid")
    ) -> int:
        """Add a payment to an invoice. Returns the payment ID.

        The invoice must be validated (status 1); Dolibarr rejects payments on drafts.
        Without ``amount`` the full remaining amount is paid (POST invoices/{id}/payments).
        With ``amount`` a partial payment is recorded via invoices/paymentsdistributed;
        the invoice stays open with the remainder reduced accordingly.
        Payment mode and bank account are auto-resolved when omitted:
        - payment_mode_id: uses wire transfer (Virement/VIR); pass the cash mode (LIQ) for cash
        - account_id: derived from the payment mode and the account type (Dolibarr field
          ``type``: savings, current or cash). Cash (LIQ) goes to the only open cash account,
          every other mode to the only open non-cash account. Closed accounts are ignored.
          With a single open account overall that one is used, except a non-cash payment on
          a cash account, which aborts. If no account or several match, the call aborts and
          lists the open accounts with ID and type: repeat it with ``account_id``.
        An explicit ``account_id`` is always used as given.
        """
        client = _require_client()

        if amount is not None and amount <= 0:
            raise ValueError("amount must be greater than 0")

        if payment_mode_id is None:
            modes = await client.get_payment_modes()
            vir = next((m for m in modes if m.get("code") == "VIR"), None)
            if vir:
                payment_mode_id = int(vir["id"])
            elif modes:
                payment_mode_id = int(modes[0]["id"])
            else:
                raise ValueError("No payment modes configured in Dolibarr")
        elif account_id is None:
            modes = await client.get_payment_modes()

        if account_id is None:
            mode = next((m for m in modes if str(m.get("id")) == str(payment_mode_id)), None)
            if mode is None:
                raise ValueError(
                    f"Payment mode ID {payment_mode_id} not found in Dolibarr; "
                    "cannot derive the account, please check the ID or specify account_id"
                )
            mode_code = mode.get("code")
            accounts = await client.get_bank_accounts()
            account_id = _resolve_account_id(accounts, is_cash=mode_code == CASH_MODE_CODE)

        payload = {
            "datepaye": date,
            "paymentid": payment_mode_id,
            "closepaidinvoices": "yes" if close_paid else "no",
            "accountid": account_id,
            "num_payment": num_payment or "",
            "comment": comment or "",
        }

        if amount is None:
            return await client.add_payment_to_invoice(invoice_id, payload)

        payload["arrayofamounts"] = {
            str(invoice_id): {"amount": f"{amount:.2f}", "multicurrency_amount": ""}
        }
        return await client.add_distributed_payment(payload)

    @mcp.tool()
    async def get_invoice_payments(
        invoice_id: int = Field(..., description="Invoice ID")
    ) -> List[dict]:
        """List payments recorded on an invoice (amount, date, type, num, ref).

        Use this to check what has already been paid before recording a payment,
        and to verify the remaining amount afterwards.
        """
        client = _require_client()
        return await client.get_invoice_payments(invoice_id)

    @mcp.tool()
    async def delete_invoice(
        invoice_id: int = Field(..., description="Invoice ID to delete")
    ) -> int:
        """Delete an invoice (draft only). Returns the deleted invoice ID."""
        client = _require_client()
        await client.delete_invoice(invoice_id)
        return invoice_id

    @mcp.tool()
    async def update_invoice_line(
        invoice_id: int = Field(..., description="Invoice ID"),
        line_id: int = Field(..., description="Line ID"),
        description: Optional[str] = Field(None, description="Line description"),
        unit_price: Optional[float] = Field(None, description="Unit price (net)"),
        quantity: Optional[float] = Field(None, description="Quantity"),
        vat_rate: Optional[float] = Field(None, description="VAT rate (%)")
    ) -> int:
        """Update a line in an invoice (draft only). Returns the line ID."""
        client = _require_client()

        if all(v is None for v in (description, unit_price, quantity, vat_rate)):
            raise ValueError("At least one field must be provided for update")

        # Fetch current line data to preserve unprovided fields
        invoice_data = await client.get_invoice_by_id(invoice_id)
        current_line = None
        for line in invoice_data.get("lines", []):
            if int(line.get("id", 0)) == line_id:
                current_line = line
                break
        if current_line is None:
            raise ValueError(f"Line {line_id} not found in invoice {invoice_id}")

        # Build payload from current values, override with provided values
        payload = {
            "desc": current_line.get("desc", ""),
            "subprice": str(current_line.get("subprice", 0)),
            "qty": str(current_line.get("qty", 0)),
            "tva_tx": str(current_line.get("tva_tx", 0)),
            "product_type": current_line.get("product_type", 0),
        }
        if current_line.get("fk_product"):
            payload["fk_product"] = current_line["fk_product"]

        if description is not None:
            payload["desc"] = description
        if unit_price is not None:
            payload["subprice"] = str(unit_price)
        if quantity is not None:
            payload["qty"] = str(quantity)
        if vat_rate is not None:
            payload["tva_tx"] = str(vat_rate)

        await client.update_invoice_line(invoice_id, line_id, payload)
        return line_id

    @mcp.tool()
    async def delete_invoice_line(
        invoice_id: int = Field(..., description="Invoice ID"),
        line_id: int = Field(..., description="Line ID to delete")
    ) -> int:
        """Delete a line from an invoice (draft only). Returns the deleted line ID."""
        client = _require_client()
        await client.delete_invoice_line(invoice_id, line_id)
        return line_id
