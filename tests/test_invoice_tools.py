"""Tests for Invoice MCP Tools."""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

import pytest
from unittest.mock import AsyncMock

from dolibarr_mcp import state as state_module
from dolibarr_mcp.models import InvoiceLine
from dolibarr_mcp.tools.invoices import register_invoice_tools


@pytest.fixture
def mock_client():
    """Create a mock client and inject it into global state."""
    client = AsyncMock()
    state_module.set_client(client)
    yield client
    state_module.set_client(None)


@pytest.fixture
def invoice_tools():
    """Register invoice tools so the inner functions are accessible."""
    mcp = AsyncMock()
    # Capture registered functions
    registered = {}

    def tool_decorator():
        def wrapper(fn):
            registered[fn.__name__] = fn
            return fn
        return wrapper

    mcp.tool = tool_decorator
    register_invoice_tools(mcp)
    return registered


@pytest.mark.asyncio
async def test_delete_invoice_calls_client(mock_client, invoice_tools):
    """delete_invoice calls client.delete_invoice and returns the invoice_id."""
    mock_client.delete_invoice.return_value = None

    result = await invoice_tools["delete_invoice"](invoice_id=42)

    assert result == 42
    mock_client.delete_invoice.assert_awaited_once_with(42)


@pytest.mark.asyncio
async def test_delete_invoice_line_calls_client(mock_client, invoice_tools):
    """delete_invoice_line calls client.delete_invoice_line and returns the line_id."""
    mock_client.delete_invoice_line.return_value = None

    result = await invoice_tools["delete_invoice_line"](invoice_id=10, line_id=55)

    assert result == 55
    mock_client.delete_invoice_line.assert_awaited_once_with(10, 55)


@pytest.mark.asyncio
async def test_update_invoice_line_calls_client(mock_client, invoice_tools):
    """update_invoice_line maps fields correctly and calls client."""
    mock_client.get_invoice_by_id.return_value = {
        "lines": [{"id": 7, "desc": "Old desc", "subprice": "50.0", "qty": "1", "tva_tx": "7.0", "product_type": 0}]
    }
    mock_client.update_invoice_line.return_value = None

    result = await invoice_tools["update_invoice_line"](
        invoice_id=10,
        line_id=7,
        description="Updated desc",
        unit_price=99.50,
        quantity=3.0,
        vat_rate=19.0,
    )

    assert result == 7
    mock_client.update_invoice_line.assert_awaited_once_with(
        10,
        7,
        {
            "desc": "Updated desc",
            "subprice": "99.5",
            "qty": "3.0",
            "tva_tx": "19.0",
            "product_type": 0,
        },
    )


@pytest.mark.asyncio
async def test_update_invoice_line_partial_preserves_existing(mock_client, invoice_tools):
    """update_invoice_line with only some fields preserves existing line data."""
    mock_client.get_invoice_by_id.return_value = {
        "lines": [
            {"id": 7, "desc": "Original description", "subprice": "100.0", "qty": "2", "tva_tx": "7.0", "product_type": 1, "fk_product": 42}
        ]
    }
    mock_client.update_invoice_line.return_value = None

    result = await invoice_tools["update_invoice_line"](
        invoice_id=10, line_id=7,
        description=None, unit_price=None, quantity=None, vat_rate=19.0,
    )

    assert result == 7
    mock_client.update_invoice_line.assert_awaited_once_with(
        10, 7, {
            "desc": "Original description",
            "subprice": "100.0",
            "qty": "2",
            "tva_tx": "19.0",
            "product_type": 1,
            "fk_product": 42,
        }
    )


@pytest.mark.asyncio
async def test_update_invoice_line_no_fields_raises(mock_client, invoice_tools):
    """update_invoice_line raises ValueError when no optional fields are given."""
    with pytest.raises(ValueError, match="At least one field"):
        await invoice_tools["update_invoice_line"](
            invoice_id=10, line_id=7,
            description=None, unit_price=None, quantity=None, vat_rate=None,
        )


@pytest.mark.asyncio
async def test_create_invoice_without_lines(mock_client, invoice_tools):
    """create_invoice without lines creates header only, no add_invoice_line calls."""
    mock_client.create_invoice.return_value = 100

    result = await invoice_tools["create_invoice"](
        customer_id=1, date="2025-01-01", lines=None, cond_reglement_code=None
    )

    assert result == 100
    mock_client.create_invoice.assert_awaited_once()
    mock_client.add_invoice_line.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_invoice_with_lines(mock_client, invoice_tools):
    """create_invoice with lines creates header then adds each line."""
    mock_client.create_invoice.return_value = 200
    mock_client.add_invoice_line.return_value = 1

    lines = [
        InvoiceLine(desc="Line 1", subprice="10.00", qty="2", tva_tx="20.0"),
        InvoiceLine(desc="Line 2", subprice="5.00", qty="1", tva_tx="10.0"),
    ]

    result = await invoice_tools["create_invoice"](
        customer_id=1, date="2025-01-01", lines=lines, cond_reglement_code=None
    )

    assert result == 200
    mock_client.create_invoice.assert_awaited_once()
    assert mock_client.add_invoice_line.await_count == 2


@pytest.mark.asyncio
async def test_create_invoice_resolves_payment_terms(mock_client, invoice_tools):
    """create_invoice resolves cond_reglement_code to cond_reglement_id via dictionary."""
    mock_client.create_invoice.return_value = 300
    mock_client.get_payment_terms.return_value = [
        {"id": "1", "code": "RECEP"},
        {"id": "3", "code": "30D"},
    ]

    result = await invoice_tools["create_invoice"](
        customer_id=1, date="2025-01-01", lines=None, cond_reglement_code="30D"
    )

    assert result == 300
    payload = mock_client.create_invoice.await_args.args[0]
    assert payload["cond_reglement_id"] == 3


@pytest.mark.asyncio
async def test_create_invoice_unknown_payment_terms_raises(mock_client, invoice_tools):
    """create_invoice raises ValueError for an unknown cond_reglement_code."""
    mock_client.get_payment_terms.return_value = [{"id": "1", "code": "RECEP"}]

    with pytest.raises(ValueError, match="Unknown payment terms code"):
        await invoice_tools["create_invoice"](
            customer_id=1, date="2025-01-01", lines=None, cond_reglement_code="NOPE"
        )

    mock_client.create_invoice.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_invoice_resolves_payment_terms(mock_client, invoice_tools):
    """update_invoice resolves cond_reglement_code and forwards cond_reglement_id."""
    mock_client.update_invoice.return_value = 42
    mock_client.get_payment_terms.return_value = [
        {"id": "1", "code": "RECEP"},
        {"id": "3", "code": "30D"},
    ]

    result = await invoice_tools["update_invoice"](
        invoice_id=42, date=None, payment_mode_id=None,
        cond_reglement_code="30D", note_public=None, note_private=None
    )

    assert result == 42
    mock_client.update_invoice.assert_awaited_once_with(42, {"cond_reglement_id": 3})


@pytest.mark.asyncio
async def test_update_invoice_unknown_payment_terms_raises(mock_client, invoice_tools):
    """update_invoice raises ValueError for an unknown cond_reglement_code."""
    mock_client.get_payment_terms.return_value = [{"id": "1", "code": "RECEP"}]

    with pytest.raises(ValueError, match="Unknown payment terms code"):
        await invoice_tools["update_invoice"](
            invoice_id=42, cond_reglement_code="NOPE"
        )

    mock_client.update_invoice.assert_not_awaited()


@pytest.mark.asyncio
async def test_validate_invoice_returns_updated_state(mock_client, invoice_tools):
    """validate_invoice calls client and returns InvoiceResult."""
    mock_client.validate_invoice.return_value = None
    mock_client.get_invoice_by_id.return_value = {
        "id": 42, "ref": "FA2501-0001", "socid": 1,
        "total_ht": "100.0", "total_tva": "19.0", "total_ttc": "119.0",
        "statut": 1, "paye": 0, "status": 1, "date": 1700000000,
    }

    result = await invoice_tools["validate_invoice"](invoice_id=42)

    mock_client.validate_invoice.assert_awaited_once_with(42)
    mock_client.get_invoice_by_id.assert_awaited_once_with(42)
    assert result.id == 42
    assert result.status == 1


@pytest.mark.asyncio
async def test_set_invoice_to_draft_calls_client(mock_client, invoice_tools):
    """set_invoice_to_draft calls client and returns InvoiceResult."""
    mock_client.set_invoice_to_draft.return_value = None
    mock_client.get_invoice_by_id.return_value = {
        "id": 42, "ref": "FA2501-0001", "socid": 1,
        "total_ht": "100.0", "total_tva": "19.0", "total_ttc": "119.0",
        "statut": 0, "paye": 0, "status": 0, "date": 1700000000,
    }

    result = await invoice_tools["set_invoice_to_draft"](invoice_id=42)

    mock_client.set_invoice_to_draft.assert_awaited_once_with(42)
    mock_client.get_invoice_by_id.assert_awaited_once_with(42)
    assert result.id == 42
    assert result.status == 0


@pytest.mark.asyncio
async def test_add_payment_full_remainder_uses_invoice_endpoint(mock_client, invoice_tools):
    """Without amount, add_payment_to_invoice pays the full remainder via invoices/{id}/payments."""
    mock_client.get_bank_accounts.return_value = [{"id": "1", "label": "Bank"}]
    mock_client.get_payment_modes.return_value = [{"id": "2", "code": "VIR"}]
    mock_client.add_payment_to_invoice.return_value = 77

    result = await invoice_tools["add_payment_to_invoice"](
        invoice_id=282, date="2026-08-06", amount=None, payment_mode_id=None,
        account_id=None, num_payment=None, comment="Anzahlung", close_paid=True
    )

    assert result == 77
    mock_client.add_distributed_payment.assert_not_awaited()
    mock_client.add_payment_to_invoice.assert_awaited_once_with(282, {
        "datepaye": "2026-08-06",
        "paymentid": 2,
        "closepaidinvoices": "yes",
        "accountid": 1,
        "num_payment": "",
        "comment": "Anzahlung",
    })


@pytest.mark.asyncio
async def test_add_payment_partial_uses_distributed_endpoint(mock_client, invoice_tools):
    """With amount, add_payment_to_invoice records a partial payment via paymentsdistributed."""
    mock_client.add_distributed_payment.return_value = 78

    result = await invoice_tools["add_payment_to_invoice"](
        invoice_id=282, date="2026-08-06", amount=2000.0, payment_mode_id=4,
        account_id=1, num_payment="UEB-123", comment=None, close_paid=True
    )

    assert result == 78
    mock_client.add_payment_to_invoice.assert_not_awaited()
    mock_client.get_bank_accounts.assert_not_awaited()
    mock_client.get_payment_modes.assert_not_awaited()
    mock_client.add_distributed_payment.assert_awaited_once_with({
        "datepaye": "2026-08-06",
        "paymentid": 4,
        "closepaidinvoices": "yes",
        "accountid": 1,
        "num_payment": "UEB-123",
        "comment": "",
        "arrayofamounts": {"282": {"amount": "2000.00", "multicurrency_amount": ""}},
    })


MODES = [
    {"id": "2", "code": "VIR"},
    {"id": "4", "code": "LIQ"},
    {"id": "6", "code": "CB"},
]
CURRENT = {"id": "1", "label": "Current account", "type": "1", "clos": "0", "status": "0"}
CASH = {"id": "2", "label": "Cash desk", "type": "2", "clos": "0", "status": "0"}


async def _pay(invoice_tools, **kwargs):
    args = dict(
        invoice_id=10, date="2026-01-15", amount=None, payment_mode_id=None,
        account_id=None, num_payment=None, comment=None, close_paid=True,
    )
    args.update(kwargs)
    return await invoice_tools["add_payment_to_invoice"](**args)


@pytest.mark.asyncio
async def test_add_payment_cash_mode_picks_the_cash_account(mock_client, invoice_tools):
    """Payment mode LIQ goes to the only open cash account when two accounts exist."""
    mock_client.get_bank_accounts.return_value = [CURRENT, CASH]
    mock_client.get_payment_modes.return_value = MODES
    mock_client.add_payment_to_invoice.return_value = 5

    await _pay(invoice_tools, payment_mode_id=4)

    payload = mock_client.add_payment_to_invoice.await_args.args[1]
    assert payload["accountid"] == 2
    assert payload["paymentid"] == 4


@pytest.mark.asyncio
async def test_add_payment_default_mode_picks_the_non_cash_account(mock_client, invoice_tools):
    """Default mode (wire transfer) goes to the only open non-cash account."""
    mock_client.get_bank_accounts.return_value = [CASH, CURRENT]
    mock_client.get_payment_modes.return_value = MODES
    mock_client.add_payment_to_invoice.return_value = 5

    await _pay(invoice_tools)

    assert mock_client.add_payment_to_invoice.await_args.args[1]["accountid"] == 1


@pytest.mark.asyncio
async def test_add_payment_other_mode_picks_the_non_cash_account(mock_client, invoice_tools):
    """Any non-cash mode (e.g. card) goes to the only open non-cash account."""
    mock_client.get_bank_accounts.return_value = [CURRENT, CASH]
    mock_client.get_payment_modes.return_value = MODES
    mock_client.add_payment_to_invoice.return_value = 5

    await _pay(invoice_tools, payment_mode_id=6)

    assert mock_client.add_payment_to_invoice.await_args.args[1]["accountid"] == 1


@pytest.mark.asyncio
async def test_add_payment_account_resolution_applies_to_partial_payments(mock_client, invoice_tools):
    """The account is derived for the paymentsdistributed path as well."""
    mock_client.get_bank_accounts.return_value = [CURRENT, CASH]
    mock_client.get_payment_modes.return_value = MODES
    mock_client.add_distributed_payment.return_value = 6

    await _pay(invoice_tools, payment_mode_id=4, amount=50.0)

    assert mock_client.add_distributed_payment.await_args.args[0]["accountid"] == 2


@pytest.mark.asyncio
async def test_add_payment_closed_accounts_do_not_count(mock_client, invoice_tools):
    """A closed second account is ignored: the single open account is used, whatever its kind."""
    closed = {"id": "3", "label": "Old account", "type": "1", "clos": "1", "status": "1"}
    mock_client.get_bank_accounts.return_value = [closed, CURRENT]
    mock_client.get_payment_modes.return_value = MODES
    mock_client.add_payment_to_invoice.return_value = 5

    await _pay(invoice_tools, payment_mode_id=4)

    assert mock_client.add_payment_to_invoice.await_args.args[1]["accountid"] == 1


@pytest.mark.asyncio
async def test_add_payment_closed_cash_account_is_not_chosen(mock_client, invoice_tools):
    """Cash payment with two open bank accounts and only a closed cash account lists accounts and aborts."""
    closed_cash = {"id": "9", "label": "Closed cash", "type": "2", "clos": "1", "status": "1"}
    other = {"id": "4", "label": "Second account", "type": "0", "clos": "0", "status": "0"}
    mock_client.get_bank_accounts.return_value = [CURRENT, other, closed_cash]
    mock_client.get_payment_modes.return_value = MODES

    with pytest.raises(ValueError) as exc:
        await _pay(invoice_tools, payment_mode_id=4)

    msg = str(exc.value)
    assert "ID 9" not in msg
    assert "ID 1" in msg and "ID 4" in msg
    assert "cash" in msg
    mock_client.add_payment_to_invoice.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_payment_unknown_account_type_is_not_guessed(mock_client, invoice_tools):
    """Accounts without a type are never matched by kind; the call aborts with the list."""
    untyped_a = {"id": "1", "label": "First", "clos": "0"}
    untyped_b = {"id": "2", "label": "Second", "clos": "0"}
    mock_client.get_bank_accounts.return_value = [untyped_a, untyped_b]
    mock_client.get_payment_modes.return_value = MODES

    with pytest.raises(ValueError, match="account_id") as exc:
        await _pay(invoice_tools, payment_mode_id=4)

    assert "unknown" in str(exc.value)
    mock_client.add_payment_to_invoice.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_payment_unknown_mode_id_aborts_when_deriving_account(mock_client, invoice_tools):
    """A payment mode ID missing from the dictionary aborts instead of being treated as non-cash."""
    mock_client.get_bank_accounts.return_value = [CURRENT, CASH]
    mock_client.get_payment_modes.return_value = MODES

    with pytest.raises(ValueError, match="Payment mode ID 99"):
        await _pay(invoice_tools, payment_mode_id=99)
    mock_client.add_payment_to_invoice.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_payment_ambiguous_accounts_abort_with_list(mock_client, invoice_tools):
    """Two open non-cash accounts for a transfer: abort, list ID, kind and label, never guess."""
    second = {"id": "3", "label": "Second account", "type": "0", "clos": "0", "status": "0"}
    mock_client.get_bank_accounts.return_value = [CURRENT, CASH, second]
    mock_client.get_payment_modes.return_value = MODES

    with pytest.raises(ValueError) as exc:
        await _pay(invoice_tools)

    msg = str(exc.value)
    assert "account_id" in msg
    assert "ID 1" in msg and "Current account" in msg
    assert "ID 2" in msg and "Cash desk" in msg
    assert "ID 3" in msg and "Second account" in msg
    assert "cash" in msg and "current" in msg and "savings" in msg
    mock_client.add_payment_to_invoice.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_payment_two_cash_accounts_abort(mock_client, invoice_tools):
    """Cash payment with two open cash accounts aborts."""
    cash2 = {"id": "5", "label": "Second cash desk", "type": "2", "clos": "0", "status": "0"}
    mock_client.get_bank_accounts.return_value = [CURRENT, CASH, cash2]
    mock_client.get_payment_modes.return_value = MODES

    with pytest.raises(ValueError, match="account_id"):
        await _pay(invoice_tools, payment_mode_id=4)
    mock_client.add_payment_to_invoice.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_payment_single_cash_account_rejects_transfer(mock_client, invoice_tools):
    """Only one account and it is a cash desk: a non-cash payment aborts with a clear message."""
    mock_client.get_bank_accounts.return_value = [CASH]
    mock_client.get_payment_modes.return_value = MODES

    with pytest.raises(ValueError, match="cash"):
        await _pay(invoice_tools)
    mock_client.add_payment_to_invoice.assert_not_awaited()


@pytest.mark.asyncio
async def test_add_payment_single_cash_account_accepts_cash(mock_client, invoice_tools):
    """Only one account and it is a cash desk: cash payment works."""
    mock_client.get_bank_accounts.return_value = [CASH]
    mock_client.get_payment_modes.return_value = MODES
    mock_client.add_payment_to_invoice.return_value = 5

    await _pay(invoice_tools, payment_mode_id=4)

    assert mock_client.add_payment_to_invoice.await_args.args[1]["accountid"] == 2


@pytest.mark.asyncio
async def test_add_payment_single_account_keeps_todays_behaviour_for_cash(mock_client, invoice_tools):
    """Only one account and it is a bank account: cash payment is booked there, as before."""
    mock_client.get_bank_accounts.return_value = [CURRENT]
    mock_client.get_payment_modes.return_value = MODES
    mock_client.add_payment_to_invoice.return_value = 5

    await _pay(invoice_tools, payment_mode_id=4)

    assert mock_client.add_payment_to_invoice.await_args.args[1]["accountid"] == 1


@pytest.mark.asyncio
async def test_add_payment_no_open_account_aborts(mock_client, invoice_tools):
    """No open account at all aborts with a clear message."""
    closed = {"id": "3", "label": "Old account", "type": "1", "clos": "1", "status": "1"}
    mock_client.get_bank_accounts.return_value = [closed]
    mock_client.get_payment_modes.return_value = MODES

    with pytest.raises(ValueError, match="No open bank account"):
        await _pay(invoice_tools)


@pytest.mark.asyncio
async def test_add_payment_explicit_account_is_used_as_given(mock_client, invoice_tools):
    """An explicit account_id is used unchanged, even for a transfer on the cash account."""
    mock_client.get_payment_modes.return_value = MODES
    mock_client.add_payment_to_invoice.return_value = 5

    await _pay(invoice_tools, account_id=2)

    mock_client.get_bank_accounts.assert_not_awaited()
    assert mock_client.add_payment_to_invoice.await_args.args[1]["accountid"] == 2


@pytest.mark.asyncio
async def test_add_payment_rejects_non_positive_amount(mock_client, invoice_tools):
    """add_payment_to_invoice raises ValueError for amount <= 0 before any API call."""
    with pytest.raises(ValueError, match="greater than 0"):
        await invoice_tools["add_payment_to_invoice"](
            invoice_id=282, date="2026-08-06", amount=0, payment_mode_id=4, account_id=1
        )
    mock_client.add_distributed_payment.assert_not_awaited()
    mock_client.add_payment_to_invoice.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_invoice_payments_calls_client(mock_client, invoice_tools):
    """get_invoice_payments returns the client's payment list."""
    payments = [{"amount": "2000", "date": "2026-08-06", "type": "VIR", "num": "", "ref": "PAY1"}]
    mock_client.get_invoice_payments.return_value = payments

    result = await invoice_tools["get_invoice_payments"](invoice_id=282)

    assert result == payments
    mock_client.get_invoice_payments.assert_awaited_once_with(282)
