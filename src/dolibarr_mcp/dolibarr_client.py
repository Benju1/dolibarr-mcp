"""Professional Dolibarr API client with comprehensive CRUD operations."""

import json
import logging
from typing import Any, Dict, List, Optional

import aiohttp
from aiohttp import ClientSession, ClientTimeout

from .config import Config


class DolibarrAPIError(Exception):
    """Custom exception for Dolibarr API errors."""
    
    def __init__(self, message: str, status_code: Optional[int] = None, response_data: Optional[Dict] = None):
        self.message = message
        self.status_code = status_code
        self.response_data = response_data
        super().__init__(self.message)


class DolibarrClient:
    """Professional Dolibarr API client with comprehensive functionality."""
    
    _RETRYABLE_CONNECTION_ERRORS = (aiohttp.ServerDisconnectedError, aiohttp.ClientOSError)

    def __init__(self, config: Config):
        """Initialize the Dolibarr client."""
        self.config = config
        self.base_url = config.dolibarr_url.rstrip('/')
        self.api_key = config.api_key
        self.session: Optional[ClientSession] = None
        self.logger = logging.getLogger(__name__)
        
        # Configure timeout
        self.timeout = ClientTimeout(total=30, connect=10)
    
    async def __aenter__(self):
        """Async context manager entry."""
        await self.start_session()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit."""
        await self.close_session()
    
    async def start_session(self):
        """Start the HTTP session."""
        if not self.session:
            # force_close: no keep-alive reuse. Apache closes idle connections,
            # and the long-running MCP server would otherwise send the next
            # request on a dead connection ("Server disconnected").
            self.session = aiohttp.ClientSession(
                timeout=self.timeout,
                connector=aiohttp.TCPConnector(force_close=True),
                headers={
                    "DOLAPIKEY": self.api_key,
                    "Content-Type": "application/json",
                    "Accept": "application/json"
                }
            )
    
    async def close_session(self):
        """Close the HTTP session."""
        if self.session:
            await self.session.close()
            self.session = None

    @staticmethod
    def _extract_identifier(response: Any) -> Any:
        """Return the identifier from Dolibarr responses when available."""
        if isinstance(response, dict):
            if "id" in response:
                return response["id"]
            success = response.get("success")
            if isinstance(success, dict) and "id" in success:
                return success["id"]
        return response

    @staticmethod
    def _merge_payload(data: Optional[Dict[str, Any]] = None, **kwargs) -> Dict[str, Any]:
        """Merge an optional dictionary with keyword overrides."""
        payload: Dict[str, Any] = {}
        if data:
            payload.update(data)
        if kwargs:
            payload.update(kwargs)
        return payload

    
    async def request(
        self,
        method: str,
        endpoint: str,
        params: Optional[Dict] = None,
        data: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """Public helper retained for compatibility with legacy integrations and tests.

        A GET that loses the connection before a response is retried once.
        Writes are never retried: the client cannot know whether Dolibarr
        already processed them (duplicate proposal, line or invoice).
        """
        try:
            return await self._make_request(method, endpoint, params=params, data=data)
        except DolibarrAPIError as e:
            if method.upper() != "GET" or not isinstance(e.__cause__, self._RETRYABLE_CONNECTION_ERRORS):
                raise
            self.logger.debug(f"Retrying GET {endpoint} after connection loss: {e}")
            return await self._make_request(method, endpoint, params=params, data=data)

    def _build_url(self, endpoint: str) -> str:
        """Build full API URL."""
        endpoint = endpoint.lstrip('/')
        base = self.base_url.rstrip('/')

        if endpoint == "status":
            base_without_index = base.replace('/index.php', '')
            return f"{base_without_index}/status"

        return f"{base}/{endpoint}"

    async def _make_request(
        self, 
        method: str, 
        endpoint: str, 
        params: Optional[Dict] = None,
        data: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """Make HTTP request to Dolibarr API."""
        if not self.session:
            await self.start_session()
        
        url = self._build_url(endpoint)
        
        try:
            self.logger.debug(f"Making {method} request to {url}")

            kwargs = {
                "params": params or {},
            }

            if data and method.upper() in ["POST", "PUT"]:
                kwargs["json"] = data

            async with self.session.request(method, url, **kwargs) as response:
                response_text = await response.text()

                # Log response for debugging
                self.logger.debug(f"Response status: {response.status}")
                self.logger.debug(f"Response text: {response_text[:500]}...")
                
                # Try to parse JSON response
                try:
                    response_data = json.loads(response_text) if response_text else {}
                except json.JSONDecodeError:
                    response_data = {"raw_response": response_text}
                
                # Handle error responses
                if response.status >= 400:
                    error_msg = f"HTTP {response.status}: {response.reason}"
                    if isinstance(response_data, dict):
                        if "error" in response_data:
                            error_details = response_data["error"]
                            if isinstance(error_details, dict):
                                error_msg = error_details.get("message", error_msg)
                                if "code" in error_details:
                                    error_msg = f"{error_msg} (Code: {error_details['code']})"
                                # RestException details (third constructor argument)
                                # land next to code and message.
                                extra = {
                                    k: v for k, v in error_details.items()
                                    if k not in ("code", "message")
                                }
                                if extra:
                                    error_msg = f"{error_msg} {json.dumps(extra, ensure_ascii=False, default=str)}"
                            elif isinstance(error_details, list):
                                error_msg = "; ".join(str(e) for e in error_details)
                            else:
                                error_msg = str(error_details)
                        elif "message" in response_data:
                            error_msg = response_data["message"]
                        if "errors" in response_data:
                            errors = response_data["errors"]
                            if isinstance(errors, dict):
                                details = "; ".join(f"{k}: {v}" for k, v in errors.items())
                                error_msg = f"{error_msg} [{details}]"
                            elif isinstance(errors, list):
                                details = "; ".join(str(e) for e in errors)
                                error_msg = f"{error_msg} [{details}]"
                        # Restler outside production mode names the PHP file and
                        # line that threw: often the only hint when Dolibarr's
                        # own message is empty ("Bad Request: , Array").
                        debug = response_data.get("debug")
                        if isinstance(debug, dict) and debug.get("source"):
                            error_msg = f"{error_msg} (source: {debug['source']})"
                    elif isinstance(response_data, str):
                        error_msg = response_data

                    raise DolibarrAPIError(
                        message=error_msg,
                        status_code=response.status,
                        response_data=response_data
                    )
                
                return response_data
                
        except aiohttp.ClientError as e:
            # For status endpoint, try alternative URL if first attempt fails
            if endpoint == "status" and not url.endswith("/api/status"):
                try:
                    # Try with /api/index.php/setup/modules as alternative
                    alt_url = f"{self.base_url}/setup/modules"
                    self.logger.debug(f"Status failed, trying alternative: {alt_url}")
                    
                    async with self.session.get(alt_url) as response:
                        if response.status == 200:
                            # Return a status-like response
                            return {
                                "success": 1,
                                "dolibarr_version": "API Available",
                                "api_version": "1.0"
                            }
                except:
                    pass
            
            # Keep the transport-level cause (DNS, refused, TLS, timeout) visible,
            # e.g. "ClientConnectorDNSError: Cannot connect to host erp.example.com:443"
            raise DolibarrAPIError(
                f"HTTP client error on {method} {endpoint}: {type(e).__name__}: {e}"
            ) from e
        except Exception as e:
            if isinstance(e, DolibarrAPIError):
                raise
            raise DolibarrAPIError(
                f"Unexpected error on {method} {endpoint}: {type(e).__name__}: {e}"
            ) from e
    
    # ============================================================================
    # SYSTEM ENDPOINTS
    # ============================================================================
    
    async def test_connection(self) -> Dict[str, Any]:
        """Compatibility helper that proxies to get_status."""
        return await self.get_status()

    async def get_status(self) -> Dict[str, Any]:
        """Get API status and version information."""
        try:
            # First try the standard status endpoint
            return await self.request("GET", "status")
        except DolibarrAPIError as status_error:
            # If status fails, try to get module list as a connectivity test
            try:
                result = await self.request("GET", "setup/modules")
                if result:
                    return {
                        "success": 1,
                        "dolibarr_version": "Connected",
                        "api_version": "1.0",
                        "modules_available": isinstance(result, (list, dict))
                    }
            except DolibarrAPIError:
                pass

            # If all else fails, try a simple user list
            try:
                result = await self.request("GET", "users?limit=1")
                if result is not None:
                    return {
                        "success": 1,
                        "dolibarr_version": "API Working",
                        "api_version": "1.0"
                    }
            except DolibarrAPIError as e:
                raise DolibarrAPIError(
                    f"Cannot connect to Dolibarr API ({e}). Please check your configuration.",
                    status_code=e.status_code,
                ) from status_error
    
    # ============================================================================
    # USER MANAGEMENT
    # ============================================================================
    
    async def get_users(self, limit: int = 100, page: int = 1) -> List[Dict[str, Any]]:
        """Get list of users."""
        params = {"limit": limit}
        if page > 1:
            params["page"] = page
        
        result = await self.request("GET", "users", params=params)
        return result if isinstance(result, list) else []
    
    async def get_user_by_id(self, user_id: int) -> Dict[str, Any]:
        """Get specific user by ID."""
        return await self.request("GET", f"users/{user_id}")
    
    async def create_user(
        self,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Create a new user."""
        payload = self._merge_payload(data, **kwargs)
        result = await self.request("POST", "users", data=payload)
        return self._extract_identifier(result)

    async def update_user(
        self,
        user_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Update an existing user."""
        payload = self._merge_payload(data, **kwargs)
        return await self.request("PUT", f"users/{user_id}", data=payload)

    async def delete_user(self, user_id: int) -> Dict[str, Any]:
        """Delete a user."""
        return await self.request("DELETE", f"users/{user_id}")
    
    # ============================================================================
    # CUSTOMER/THIRD PARTY MANAGEMENT
    # ============================================================================
    
    async def search_customers(self, sqlfilters: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Search customers using SQL filters."""
        params = {"limit": limit, "sqlfilters": sqlfilters}
        result = await self.request("GET", "thirdparties", params=params)
        return result if isinstance(result, list) else []

    async def get_customers(self, limit: int = 100, page: int = 1) -> List[Dict[str, Any]]:
        """Get list of customers/third parties."""
        params = {"limit": limit}
        if page > 1:
            params["page"] = page
        
        result = await self.request("GET", "thirdparties", params=params)
        return result if isinstance(result, list) else []
    
    async def get_customer_by_id(self, customer_id: int) -> Dict[str, Any]:
        """Get specific customer by ID."""
        return await self.request("GET", f"thirdparties/{customer_id}")
    
    async def create_customer(
        self,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Create a new customer/third party."""
        payload = self._merge_payload(data, **kwargs)

        type_value = payload.pop("type", None)
        if type_value is not None:
            payload.setdefault("client", 1 if type_value in (1, 3) else 0)
            payload.setdefault("fournisseur", 1 if type_value in (2, 3) else 0)
        else:
            payload.setdefault("client", 1)

        payload.setdefault("status", payload.get("status", 1))
        payload.setdefault("country_id", payload.get("country_id", 1))

        result = await self.request("POST", "thirdparties", data=payload)
        return self._extract_identifier(result)

    async def update_customer(
        self,
        customer_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Update an existing customer."""
        payload = self._merge_payload(data, **kwargs)

        type_value = payload.pop("type", None)
        if type_value is not None:
            payload["client"] = 1 if type_value in (1, 3) else 0
            payload["fournisseur"] = 1 if type_value in (2, 3) else 0

        return await self.request("PUT", f"thirdparties/{customer_id}", data=payload)

    async def delete_customer(self, customer_id: int) -> Dict[str, Any]:
        """Delete a customer."""
        return await self.request("DELETE", f"thirdparties/{customer_id}")
    
    # ============================================================================
    # PRODUCT MANAGEMENT
    # ============================================================================
    
    async def search_products(self, sqlfilters: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Search products using SQL filters."""
        params = {"limit": limit, "sqlfilters": sqlfilters}
        result = await self.request("GET", "products", params=params)
        return result if isinstance(result, list) else []

    async def get_products(self, limit: int = 100, page: int = 0, category_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """Get list of products."""
        params = {"limit": limit}
        if page > 0:
            params["page"] = page
        if category_id:
            params["category"] = category_id
            
        result = await self.request("GET", "products", params=params)
        return result if isinstance(result, list) else []
    
    async def get_product_by_id(self, product_id: int) -> Dict[str, Any]:
        """Get specific product by ID."""
        return await self.request("GET", f"products/{product_id}")
    
    async def create_product(
        self,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Create a new product or service."""
        payload = self._merge_payload(data, **kwargs)
        result = await self.request("POST", "products", data=payload)
        return self._extract_identifier(result)

    async def update_product(
        self,
        product_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Update an existing product."""
        payload = self._merge_payload(data, **kwargs)
        return await self.request("PUT", f"products/{product_id}", data=payload)

    async def delete_product(self, product_id: int) -> Dict[str, Any]:
        """Delete a product."""
        return await self.request("DELETE", f"products/{product_id}")
    
    # ============================================================================
    # INVOICE MANAGEMENT
    # ============================================================================
    
    async def get_invoices(self, limit: int = 100, page: int = 0, status: Optional[str] = None) -> List[Dict[str, Any]]:
        """Get list of invoices."""
        params: Dict[str, Any] = {"limit": limit, "page": page}
        if status:
            params["status"] = status
        
        result = await self.request("GET", "invoices", params=params)
        return result if isinstance(result, list) else []
    
    async def search_invoices(self, sqlfilters: str = "", limit: int = 20) -> List[Dict[str, Any]]:
        """Search invoices using SQL filters."""
        params: Dict[str, Any] = {"limit": limit, "sortfield": "t.rowid", "sortorder": "DESC"}
        if sqlfilters:
            params["sqlfilters"] = sqlfilters
        result = await self.request("GET", "invoices", params=params)
        return result if isinstance(result, list) else []

    async def get_invoice_by_id(self, invoice_id: int) -> Dict[str, Any]:
        """Get specific invoice by ID."""
        return await self.request("GET", f"invoices/{invoice_id}")
    
    async def create_invoice(
        self,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Create a new invoice."""
        payload = self._merge_payload(data, **kwargs)

        # Fix: Map customer_id to socid
        if "customer_id" in payload and "socid" not in payload:
            payload["socid"] = payload.pop("customer_id")

        result = await self.request("POST", "invoices", data=payload)
        return self._extract_identifier(result)

    async def update_invoice(
        self,
        invoice_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Update an existing invoice."""
        payload = self._merge_payload(data, **kwargs)
        return await self.request("PUT", f"invoices/{invoice_id}", data=payload)

    async def delete_invoice(self, invoice_id: int) -> Dict[str, Any]:
        """Delete an invoice."""
        return await self.request("DELETE", f"invoices/{invoice_id}")

    async def add_invoice_line(
        self,
        invoice_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Add a line to an invoice."""
        payload = self._merge_payload(data, **kwargs)
        
        # Map product_id to fk_product if present
        if "product_id" in payload:
            payload["fk_product"] = payload.pop("product_id")

        # The API does not copy the unit from the product; without it the unit column stays empty on the document.
        if payload.get("fk_product") and not payload.get("fk_unit"):
            try:
                product = await self.get_product_by_id(payload["fk_product"])
            except DolibarrAPIError as e:
                self.logger.warning(f"Unit of product {payload['fk_product']} not resolved: {e}")
            else:
                if isinstance(product, dict) and product.get("fk_unit"):
                    payload["fk_unit"] = product["fk_unit"]

        return await self.request("POST", f"invoices/{invoice_id}/lines", data=payload)

    async def update_invoice_line(
        self,
        invoice_id: int,
        line_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Update a line in an invoice."""
        payload = self._merge_payload(data, **kwargs)
        return await self.request("PUT", f"invoices/{invoice_id}/lines/{line_id}", data=payload)

    async def delete_invoice_line(self, invoice_id: int, line_id: int) -> Dict[str, Any]:
        """Delete a line from an invoice."""
        return await self.request("DELETE", f"invoices/{invoice_id}/lines/{line_id}")

    async def validate_invoice(self, invoice_id: int, warehouse_id: int = 0, not_trigger: int = 0) -> Dict[str, Any]:
        """Validate an invoice."""
        payload = {
            "idwarehouse": warehouse_id,
            "not_trigger": not_trigger
        }
        return await self.request("POST", f"invoices/{invoice_id}/validate", data=payload)

    async def set_invoice_to_draft(self, invoice_id: int, warehouse_id: int = -1) -> Dict[str, Any]:
        """Set a validated invoice back to draft status."""
        payload = {"idwarehouse": warehouse_id}
        return await self.request("POST", f"invoices/{invoice_id}/settodraft", data=payload)

    async def add_payment_to_invoice(self, invoice_id: int, data: Dict[str, Any]) -> Dict[str, Any]:
        """Add a payment to an invoice (always the full remaining amount)."""
        return await self.request("POST", f"invoices/{invoice_id}/payments", data=data)

    async def add_distributed_payment(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Add a payment with explicit per-invoice amounts (partial payments).

        Uses POST /invoices/paymentsdistributed; ``data["arrayofamounts"]`` maps
        invoice IDs to ``{"amount": "...", "multicurrency_amount": ""}``.
        """
        return await self.request("POST", "invoices/paymentsdistributed", data=data)

    async def get_invoice_payments(self, invoice_id: int) -> List[Dict[str, Any]]:
        """Get the list of payments recorded on an invoice."""
        result = await self.request("GET", f"invoices/{invoice_id}/payments")
        return result if isinstance(result, list) else []

    async def get_bank_accounts(self) -> List[Dict[str, Any]]:
        """Get list of bank accounts."""
        result = await self.request("GET", "bankaccounts")
        return result if isinstance(result, list) else []

    async def get_payment_modes(self) -> List[Dict[str, Any]]:
        """Get available payment modes from the dictionary."""
        result = await self.request("GET", "setup/dictionary/payment_types")
        return result if isinstance(result, list) else []

    async def get_payment_terms(self) -> List[Dict[str, Any]]:
        """Get available payment terms/conditions from the dictionary."""
        result = await self.request("GET", "setup/dictionary/payment_terms")
        return result if isinstance(result, list) else []

    # ============================================================================
    # PROPOSAL MANAGEMENT
    # ============================================================================
    
    async def get_proposals(self, limit: int = 100, status: Optional[str] = None, sqlfilters: Optional[str] = None, thirdparty_ids: Optional[str] = None) -> List[Dict[str, Any]]:
        """Get list of proposals."""
        params = {"limit": limit}
        if status:
            params["status"] = status
        if sqlfilters:
            params["sqlfilters"] = sqlfilters
        if thirdparty_ids:
            params["thirdparty_ids"] = thirdparty_ids
        
        result = await self.request("GET", "proposals", params=params)
        return result if isinstance(result, list) else []
    
    async def get_proposal_by_id(self, proposal_id: int) -> Dict[str, Any]:
        """Get specific proposal by ID."""
        return await self.request("GET", f"proposals/{proposal_id}")
    
    async def create_proposal(
        self,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Create a new proposal."""
        payload = self._merge_payload(data, **kwargs)
        
        # Fix: Map customer_id to socid if present
        if "customer_id" in payload and "socid" not in payload:
            payload["socid"] = payload.pop("customer_id")
            
        result = await self.request("POST", "proposals", data=payload)
        return self._extract_identifier(result)
    
    async def update_proposal(
        self,
        proposal_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Update an existing proposal."""
        payload = self._merge_payload(data, **kwargs)
        return await self.request("PUT", f"proposals/{proposal_id}", data=payload)

    async def delete_proposal(self, proposal_id: int) -> Dict[str, Any]:
        """Delete a proposal."""
        return await self.request("DELETE", f"proposals/{proposal_id}")

    async def add_proposal_line(
        self,
        proposal_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Add a line to a proposal.

        Since Dolibarr 22 proposals split the route: POST {id}/line takes one
        line (postLine), POST {id}/lines takes a list (postLines). A single
        line object sent to /lines is iterated field by field and fails with
        "Bad Request: , Array". Invoices and orders still take one line on
        /lines.
        """
        payload = self._merge_payload(data, **kwargs)

        # Map product_id to fk_product if present
        if "product_id" in payload:
            payload["fk_product"] = payload.pop("product_id")

        return await self.request("POST", f"proposals/{proposal_id}/line", data=payload)

    async def update_proposal_line(
        self,
        proposal_id: int,
        line_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Update a line in a proposal."""
        payload = self._merge_payload(data, **kwargs)
        return await self.request("PUT", f"proposals/{proposal_id}/lines/{line_id}", data=payload)

    async def delete_proposal_line(self, proposal_id: int, line_id: int) -> Dict[str, Any]:
        """Delete a line from a proposal."""
        return await self.request("DELETE", f"proposals/{proposal_id}/lines/{line_id}")

    async def validate_proposal(self, proposal_id: int) -> Dict[str, Any]:
        """Validate a draft proposal (transition to Open/Signed state)."""
        payload = {}
        return await self.request("POST", f"proposals/{proposal_id}/validate", data=payload)

    async def close_proposal(self, proposal_id: int, status: int, note: str = "") -> Dict[str, Any]:
        """Close a proposal by setting its status (2=signed, 3=declined)."""
        payload = {"note_private": note} if note else {}
        return await self.request("POST", f"proposals/{proposal_id}/close/{status}", data=payload)

    async def convert_proposal_to_order(self, proposal_id: int) -> Dict[str, Any]:
        """Convert a proposal to an order."""
        payload = {}
        return await self.request("POST", f"proposals/{proposal_id}/convert", data=payload)
    
    # ============================================================================
    # ORDER MANAGEMENT
    # ============================================================================
    
    async def get_orders(self, limit: int = 100, status: Optional[str] = None) -> List[Dict[str, Any]]:
        """Get list of orders."""
        params = {"limit": limit}
        if status:
            params["status"] = status
        
        result = await self.request("GET", "orders", params=params)
        return result if isinstance(result, list) else []
    
    async def get_order_by_id(self, order_id: int) -> Dict[str, Any]:
        """Get specific order by ID."""
        return await self.request("GET", f"orders/{order_id}")
    
    async def create_order(
        self,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Create a new order."""
        payload = self._merge_payload(data, **kwargs)
        result = await self.request("POST", "orders", data=payload)
        return self._extract_identifier(result)

    async def update_order(
        self,
        order_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Update an existing order."""
        payload = self._merge_payload(data, **kwargs)
        return await self.request("PUT", f"orders/{order_id}", data=payload)

    async def delete_order(self, order_id: int) -> Dict[str, Any]:
        """Delete an order."""
        return await self.request("DELETE", f"orders/{order_id}")

    async def add_order_line(
        self,
        order_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Add a line to an order."""
        payload = self._merge_payload(data, **kwargs)
        
        # Map product_id to fk_product if present
        if "product_id" in payload:
            payload["fk_product"] = payload.pop("product_id")
            
        return await self.request("POST", f"orders/{order_id}/lines", data=payload)

    async def update_order_line(
        self,
        order_id: int,
        line_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Update a line in an order."""
        payload = self._merge_payload(data, **kwargs)
        return await self.request("PUT", f"orders/{order_id}/lines/{line_id}", data=payload)

    async def delete_order_line(self, order_id: int, line_id: int) -> Dict[str, Any]:
        """Delete a line from an order."""
        return await self.request("DELETE", f"orders/{order_id}/lines/{line_id}")

    # ============================================================================
    # CONTACT MANAGEMENT
    # ============================================================================
    
    async def get_contacts(self, limit: int = 100, page: int = 0, sqlfilters: Optional[str] = None) -> List[Dict[str, Any]]:
        """Get list of contacts."""
        params = {"limit": limit, "page": page}
        if sqlfilters:
            params["sqlfilters"] = sqlfilters
        result = await self.request("GET", "contacts", params=params)
        return result if isinstance(result, list) else []
    
    async def get_contact_by_id(self, contact_id: int) -> Dict[str, Any]:
        """Get specific contact by ID."""
        return await self.request("GET", f"contacts/{contact_id}")
    
    async def create_contact(
        self,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Create a new contact."""
        payload = self._merge_payload(data, **kwargs)
        result = await self.request("POST", "contacts", data=payload)
        return self._extract_identifier(result)

    async def update_contact(
        self,
        contact_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Update an existing contact."""
        payload = self._merge_payload(data, **kwargs)
        return await self.request("PUT", f"contacts/{contact_id}", data=payload)

    async def delete_contact(self, contact_id: int) -> Dict[str, Any]:
        """Delete a contact."""
        return await self.request("DELETE", f"contacts/{contact_id}")
    
    # ============================================================================
    # PROJECT MANAGEMENT
    # ============================================================================
    
    async def get_projects(self, limit: int = 100, page: int = 0, status: Optional[int] = None) -> List[Dict[str, Any]]:
        """Get list of projects."""
        params: Dict[str, Any] = {"limit": limit, "page": page}
        if status is not None:
            params["sqlfilters"] = f"(t.fk_statut:=:{status})"
        result = await self.request("GET", "projects", params=params)
        return result if isinstance(result, list) else []

    async def get_project_by_id(self, project_id: int) -> Dict[str, Any]:
        """Get specific project by ID."""
        return await self.request("GET", f"projects/{project_id}")

    async def search_projects(self, sqlfilters: str, limit: int = 20) -> List[Dict[str, Any]]:
        """Search projects using SQL filters."""
        params = {"limit": limit, "sqlfilters": sqlfilters}
        result = await self.request("GET", "projects", params=params)
        return result if isinstance(result, list) else []

    async def create_project(self, data: Optional[Dict[str, Any]] = None, **kwargs) -> Dict[str, Any]:
        """Create a new project."""
        payload = self._merge_payload(data, **kwargs)
        result = await self.request("POST", "projects", data=payload)
        return self._extract_identifier(result)

    async def update_project(self, project_id: int, data: Optional[Dict[str, Any]] = None, **kwargs) -> Dict[str, Any]:
        """Update an existing project."""
        payload = self._merge_payload(data, **kwargs)
        return await self.request("PUT", f"projects/{project_id}", data=payload)

    async def delete_project(self, project_id: int) -> Dict[str, Any]:
        """Delete a project."""
        return await self.request("DELETE", f"projects/{project_id}")

    async def add_project_contact(
        self, project_id: int, data: Optional[Dict[str, Any]] = None, **kwargs,
    ) -> Dict[str, Any]:
        """Add a contact to a project. Requires Dolibarr 23.0+."""
        payload = self._merge_payload(data, **kwargs)
        try:
            return await self.request("POST", f"projects/{project_id}/contacts", data=payload)
        except DolibarrAPIError as e:
            if e.status_code == 404:
                raise DolibarrAPIError(
                    "Project contacts API not available. Requires Dolibarr 23.0+ (added in PR #35459).",
                    status_code=404, response_data=e.response_data,
                ) from e
            raise

    async def get_project_contacts(self, project_id: int) -> List[Dict[str, Any]]:
        """Get contacts assigned to a project. Requires Dolibarr 23.0+."""
        try:
            result = await self.request("GET", f"projects/{project_id}/contacts")
            return result if isinstance(result, list) else []
        except DolibarrAPIError as e:
            if e.status_code == 404:
                raise DolibarrAPIError(
                    "Project contacts API not available. Requires Dolibarr 23.0+ (added in PR #35459).",
                    status_code=404, response_data=e.response_data,
                ) from e
            raise

    async def remove_project_contact(
        self, project_id: int, contact_id: int, type_contact: str,
    ) -> Dict[str, Any]:
        """Remove a contact from a project. Requires Dolibarr 23.0+."""
        try:
            return await self.request("DELETE", f"projects/{project_id}/contact/{contact_id}/{type_contact}")
        except DolibarrAPIError as e:
            if e.status_code == 404:
                raise DolibarrAPIError(
                    "Project contacts API not available. Requires Dolibarr 23.0+ (added in PR #35459).",
                    status_code=404, response_data=e.response_data,
                ) from e
            raise

    # ============================================================================
    # PRODUCT PURCHASING PRICES
    # ============================================================================

    async def get_product_purchasing_prices(self, product_id: int) -> List[Dict[str, Any]]:
        """Get supplier purchasing prices for a product."""
        result = await self.request("GET", f"products/{product_id}/purchase_prices")
        return result if isinstance(result, list) else []

    async def add_product_purchasing_price(
        self,
        product_id: int,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Add a supplier purchasing price to a product."""
        payload = self._merge_payload(data, **kwargs)
        result = await self.request("POST", f"products/{product_id}/purchase_prices", data=payload)
        return self._extract_identifier(result)

    async def delete_product_purchasing_price(self, product_id: int, price_id: int) -> Dict[str, Any]:
        """Delete a supplier purchasing price from a product."""
        return await self.request("DELETE", f"products/{product_id}/purchase_prices/{price_id}")

    # ============================================================================
    # DOCUMENT DOWNLOAD / GENERATION
    # ============================================================================

    async def download_document(self, modulepart: str, original_file: str) -> Dict[str, Any]:
        """Download a document already generated by Dolibarr.

        original_file is the relative path within the module's document
        directory (e.g. "PR2601-0001/PR2601-0001.odt"), typically taken from
        an object's `last_main_doc` field. Returns filename/content-type/
        filesize/content (base64-encoded)/encoding.
        """
        params = {"modulepart": modulepart, "original_file": original_file}
        return await self.request("GET", "documents/download", params=params)

    async def build_document(
        self,
        modulepart: str,
        original_file: str,
        doctemplate: str = "",
        langcode: str = "",
    ) -> Dict[str, Any]:
        """(Re)generate a document server-side (e.g. after editing a proposal).

        original_file only needs to resolve to the object's reference
        (Dolibarr strips the extension to look up the record), so any
        extension works regardless of the actual template output format.
        """
        payload: Dict[str, Any] = {"modulepart": modulepart, "original_file": original_file}
        if doctemplate:
            payload["doctemplate"] = doctemplate
        if langcode:
            payload["langcode"] = langcode
        return await self.request("PUT", "documents/builddoc", data=payload)

    # ============================================================================
    # RAW API CALL
    # ============================================================================
    
    async def dolibarr_raw_api(
        self,
        method: str,
        endpoint: str,
        params: Optional[Dict] = None,
        data: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """Make raw API call to any Dolibarr endpoint."""
        return await self.request(method, endpoint, params=params, data=data)
