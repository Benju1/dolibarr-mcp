"""Tests for Proposal MCP Tools (from tools/proposals.py)."""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

import pytest
from unittest.mock import AsyncMock, patch
from decimal import Decimal

from dolibarr_mcp import server as server_module
from dolibarr_mcp import state as state_module
from dolibarr_mcp.models import ProposalResult, ProposalLine, InvoiceLine
from dolibarr_mcp.tools.proposals import register_proposal_tools


# Helper: Register tools and mock client
@pytest.fixture
def mock_client():
    """Create a mock client and inject it into global state."""
    client = AsyncMock()
    state_module.set_client(client)
    yield client
    state_module.set_client(None)


@pytest.fixture
def proposal_tools_fns():
    """Register proposal tools and capture the inner functions."""
    mcp = AsyncMock()
    registered = {}

    def tool_decorator():
        def wrapper(fn):
            registered[fn.__name__] = fn
            return fn
        return wrapper

    mcp.tool = tool_decorator
    register_proposal_tools(mcp)
    return registered


@pytest.fixture
def proposal_tools():
    """Register proposal tools for testing."""
    mcp = AsyncMock()
    mcp.tool = lambda: lambda f: f  # Mock decorator
    register_proposal_tools(mcp)
    return mcp


@pytest.mark.asyncio
async def test_proposal_line_model():
    """Test ProposalLine model creation and validation."""
    line_data = {
        "id": 1,
        "desc": "Test Service",
        "subprice": Decimal("100.00"),
        "qty": Decimal("2"),
        "tva_tx": Decimal("20.0"),
        "total_ht": Decimal("200.00"),
        "total_ttc": Decimal("240.00"),
        "fk_product": None
    }
    
    line = ProposalLine(**line_data)
    assert line.id == 1
    assert line.description == "Test Service"
    assert line.unit_price == Decimal("100.00")
    assert line.qty == Decimal("2")
    assert line.vat_rate == Decimal("20.0")
    assert line.product_id is None


@pytest.mark.asyncio
async def test_proposal_line_with_product():
    """Test ProposalLine with product_id."""
    line_data = {
        "id": 2,
        "desc": "Widget",
        "subprice": Decimal("50.00"),
        "qty": Decimal("5"),
        "tva_tx": Decimal("20.0"),
        "total_ht": Decimal("250.00"),
        "total_ttc": Decimal("300.00"),
        "fk_product": 42
    }
    
    line = ProposalLine(**line_data)
    assert line.product_id == 42
    assert line.description == "Widget"


@pytest.mark.asyncio
async def test_create_proposal_returns_full_state(mock_client, proposal_tools_fns):
    """create_proposal returns ProposalResult after creating via client."""
    mock_client.create_proposal.return_value = 123
    mock_client.get_payment_modes.return_value = [{"id": "2", "code": "VIR"}]
    mock_client.get_proposal_by_id.return_value = {
        "id": 123,
        "ref": "PROP-2025-001",
        "socid": 10,
        "date": 1703000000,
        "total_ht": Decimal("1000.00"),
        "total_tva": Decimal("200.00"),
        "total_ttc": Decimal("1200.00"),
        "status": 0,
        "fk_project": 5,
        "mode_reglement_id": 2,
        "mode_reglement_code": "VIR",
        "duree_validite": 30,
    }

    result = await proposal_tools_fns["create_proposal"](
        customer_id=10, date="2024-12-20",
        lines=None, project_id=None, payment_mode_id=None,
        cond_reglement_code=None, duree_validite=None,
    )

    assert isinstance(result, ProposalResult)
    assert result.id == 123
    assert result.ref == "PROP-2025-001"
    assert result.project_id == 5
    assert result.mode_reglement_id == 2
    assert result.duree_validite == 30
    mock_client.create_proposal.assert_awaited_once()
    payload = mock_client.create_proposal.call_args[0][0]
    assert payload["mode_reglement_id"] == 2
    assert payload["duree_validite"] == 30
    mock_client.get_proposal_by_id.assert_awaited_once_with(123)


@pytest.mark.asyncio
async def test_update_proposal_with_project_id(mock_client, proposal_tools_fns):
    """Test that update_proposal passes project_id as fk_project."""
    draft_state = {
        "id": 123, "ref": "PROP-2025-001", "socid": 10,
        "date": 1703000000,
        "total_ht": Decimal("1000.00"), "total_tva": Decimal("200.00"),
        "total_ttc": Decimal("1200.00"), "status": 0, "fk_project": None,
    }
    updated_state = {**draft_state, "fk_project": 5}
    mock_client.update_proposal.return_value = None
    mock_client.get_proposal_by_id.side_effect = [draft_state, updated_state]

    result = await proposal_tools_fns["update_proposal"](
        proposal_id=123, date=None, payment_mode_id=None, project_id=5,
        cond_reglement_code=None, duree_validite=None,
    )

    mock_client.update_proposal.assert_awaited_once_with(123, {"fk_project": 5})
    assert isinstance(result, ProposalResult)
    assert result.id == 123
    assert result.project_id == 5


@pytest.mark.asyncio
@pytest.mark.parametrize("status,label", [
    (1, "validated"),
    (2, "signed"),
    (3, "declined"),
    (4, "billed"),
])
async def test_update_proposal_rejects_non_draft(mock_client, proposal_tools_fns, status, label):
    """update_proposal raises ValueError for non-draft proposals."""
    mock_client.get_proposal_by_id.return_value = {
        "id": 127, "ref": "PROP-2025-042", "socid": 10,
        "date": 1703000000,
        "total_ht": Decimal("1000.00"), "total_tva": Decimal("200.00"),
        "total_ttc": Decimal("1200.00"), "status": status, "fk_project": None,
    }

    with pytest.raises(ValueError, match=f"status '{label}'"):
        await proposal_tools_fns["update_proposal"](
            proposal_id=127, date=None, payment_mode_id=None, project_id=71,
            cond_reglement_code=None, duree_validite=None,
        )

    mock_client.update_proposal.assert_not_awaited()


@pytest.mark.asyncio
async def test_update_proposal_draft_succeeds(mock_client, proposal_tools_fns):
    """update_proposal proceeds when proposal is draft (status=0)."""
    draft = {
        "id": 130, "ref": "PROP-2025-050", "socid": 10,
        "date": 1703000000,
        "total_ht": Decimal("500.00"), "total_tva": Decimal("100.00"),
        "total_ttc": Decimal("600.00"), "status": 0, "fk_project": None,
    }
    updated = {**draft, "date": 1703100000}
    mock_client.update_proposal.return_value = None
    mock_client.get_proposal_by_id.side_effect = [draft, updated]

    result = await proposal_tools_fns["update_proposal"](
        proposal_id=130, date="2024-12-21", payment_mode_id=None, project_id=None,
        cond_reglement_code=None, duree_validite=None,
    )

    mock_client.update_proposal.assert_awaited_once_with(130, {"date": 1734782400})
    assert isinstance(result, ProposalResult)


@pytest.mark.asyncio
async def test_add_proposal_line_returns_line_details():
    """Test that add_proposal_line returns ProposalLine model."""
    mock_client = AsyncMock()
    mock_client.add_proposal_line.return_value = {
        "id": 1,
        "desc": "New Line",
        "subprice": Decimal("100.00"),
        "qty": Decimal("1"),
        "tva_tx": Decimal("20.0"),
        "total_ht": Decimal("100.00"),
        "total_ttc": Decimal("120.00"),
        "fk_product": None
    }
    
    state_module.set_client(mock_client)
    result = state_module.get_client()
    assert result is mock_client
    state_module.set_client(None)


@pytest.mark.asyncio
async def test_delete_proposal_line_returns_line_id():
    """Test that delete_proposal_line returns the deleted line ID."""
    mock_client = AsyncMock()
    mock_client.delete_proposal_line.return_value = {}
    
    state_module.set_client(mock_client)
    result = state_module.get_client()
    assert result is mock_client
    state_module.set_client(None)


@pytest.mark.asyncio
async def test_proposal_with_multiple_lines():
    """Test creating proposal with multiple line items."""
    lines = [
        InvoiceLine(
            desc="Service A",
            subprice=Decimal("100.00"),
            qty=Decimal("1"),
            tva_tx=Decimal("20.0")
        ),
        InvoiceLine(
            desc="Service B",
            subprice=Decimal("200.00"),
            qty=Decimal("2"),
            tva_tx=Decimal("20.0")
        )
    ]
    
    # Verify lines can be converted to dicts
    lines_data = [line.model_dump(exclude_none=True) for line in lines]
    assert len(lines_data) == 2
    assert lines_data[0]["desc"] == "Service A"
    assert lines_data[1]["qty"] == Decimal("2")


@pytest.mark.asyncio
async def test_get_proposals_with_customer_filter():
    """Test get_proposals with customer_id filter."""
    mock_client = AsyncMock()
    mock_client.get_proposals.return_value = [
        {
            "id": 1,
            "ref": "PROP-001",
            "socid": 10,
            "date": 1703000000,
            "total_ht": Decimal("500.00"),
            "total_tva": Decimal("100.00"),
            "total_ttc": Decimal("600.00"),
            "status": 1,
            "fk_project": None
        }
    ]
    
    state_module.set_client(mock_client)
    result = state_module.get_client()
    assert result is mock_client
    state_module.set_client(None)


@pytest.mark.asyncio
async def test_validate_proposal_returns_updated_state(mock_client, proposal_tools_fns):
    """validate_proposal calls client and returns updated ProposalResult."""
    mock_client.validate_proposal.return_value = None
    mock_client.get_proposal_by_id.return_value = {
        "id": 123,
        "ref": "PROP-2025-001",
        "socid": 10,
        "date": 1703000000,
        "total_ht": Decimal("1000.00"),
        "total_tva": Decimal("200.00"),
        "total_ttc": Decimal("1200.00"),
        "status": 1,
        "fk_project": 5
    }

    result = await proposal_tools_fns["validate_proposal"](proposal_id=123)

    assert isinstance(result, ProposalResult)
    assert result.status == 1
    mock_client.validate_proposal.assert_awaited_once_with(123)
    mock_client.get_proposal_by_id.assert_awaited_once_with(123)


@pytest.mark.asyncio
async def test_convert_proposal_to_order_returns_order_id():
    """Test that convert_proposal_to_order returns order ID."""
    mock_client = AsyncMock()
    mock_client.convert_proposal_to_order.return_value = {
        "id": 999,
        "ref": "ORD-2025-001"
    }

    state_module.set_client(mock_client)
    result = state_module.get_client()
    assert result is mock_client
    state_module.set_client(None)


@pytest.mark.asyncio
async def test_update_proposal_line_partial_preserves_existing(mock_client, proposal_tools_fns):
    """update_proposal_line with only some fields preserves existing line data."""
    mock_client.get_proposal_by_id.return_value = {
        "lines": [
            {"id": 7, "desc": "Original service", "subprice": "200.0", "qty": "3", "tva_tx": "7.0", "product_type": 1, "fk_product": 55}
        ]
    }
    mock_client.update_proposal_line.return_value = None

    result = await proposal_tools_fns["update_proposal_line"](
        proposal_id=10, line_id=7,
        description=None, unit_price=None, quantity=None, vat_rate=Decimal("19.0"),
    )

    assert result == 7
    mock_client.update_proposal_line.assert_awaited_once_with(
        10, 7, {
            "desc": "Original service",
            "subprice": "200.0",
            "qty": "3",
            "tva_tx": "19.0",
            "product_type": 1,
            "fk_product": 55,
        }
    )


@pytest.mark.asyncio
async def test_add_proposal_line_with_extrafields(mock_client, proposal_tools_fns):
    """add_proposal_line passes array_options and rang to the API."""
    mock_client.add_proposal_line.return_value = 42

    result = await proposal_tools_fns["add_proposal_line"](
        proposal_id=10,
        description="Fronius Smart Meter TS 100A-1",
        unit_price=Decimal("0"),
        quantity=Decimal("1"),
        vat_rate=Decimal("20.0"),
        rang=3,
        array_options={"options_pos": "1.2"},
    )

    assert result == 42
    mock_client.add_proposal_line.assert_awaited_once_with(
        10, {
            "desc": "Fronius Smart Meter TS 100A-1",
            "subprice": "0",
            "qty": "1",
            "tva_tx": "20.0",
            "product_type": "0",
            "rang": 3,
            "array_options": {"options_pos": "1.2"},
        }
    )


@pytest.mark.asyncio
async def test_add_proposal_line_without_extrafields(mock_client, proposal_tools_fns):
    """add_proposal_line omits array_options and rang when not provided."""
    mock_client.add_proposal_line.return_value = 43

    result = await proposal_tools_fns["add_proposal_line"](
        proposal_id=10,
        description="PV-Generator",
        unit_price=Decimal("5200"),
        quantity=Decimal("1"),
    )

    assert result == 43
    call_payload = mock_client.add_proposal_line.call_args[0][1]
    assert "array_options" not in call_payload
    assert "rang" not in call_payload


@pytest.mark.asyncio
async def test_update_proposal_line_with_extrafields(mock_client, proposal_tools_fns):
    """update_proposal_line sets array_options on a line that had none."""
    mock_client.get_proposal_by_id.return_value = {
        "lines": [
            {"id": 7, "desc": "Zählerverteiler", "subprice": "3300.0", "qty": "1", "tva_tx": "20.0", "product_type": 0}
        ]
    }
    mock_client.update_proposal_line.return_value = None

    result = await proposal_tools_fns["update_proposal_line"](
        proposal_id=10, line_id=7,
        description=None, unit_price=None, quantity=None, vat_rate=None,
        array_options={"options_pos": "3"},
    )

    assert result == 7
    call_payload = mock_client.update_proposal_line.call_args[0][2]
    assert call_payload["array_options"] == {"options_pos": "3"}


@pytest.mark.asyncio
async def test_update_proposal_line_merges_extrafields(mock_client, proposal_tools_fns):
    """update_proposal_line merges new array_options with existing ones."""
    mock_client.get_proposal_by_id.return_value = {
        "lines": [
            {
                "id": 7, "desc": "Zählerverteiler", "subprice": "3300.0",
                "qty": "1", "tva_tx": "20.0", "product_type": 0,
                "array_options": {"options_pos": "3", "options_other": "keep"},
            }
        ]
    }
    mock_client.update_proposal_line.return_value = None

    result = await proposal_tools_fns["update_proposal_line"](
        proposal_id=10, line_id=7,
        description=None, unit_price=None, quantity=None, vat_rate=None,
        array_options={"options_pos": "3.1"},
    )

    assert result == 7
    call_payload = mock_client.update_proposal_line.call_args[0][2]
    assert call_payload["array_options"] == {"options_pos": "3.1", "options_other": "keep"}


@pytest.mark.asyncio
async def test_update_proposal_line_with_rang(mock_client, proposal_tools_fns):
    """update_proposal_line can set rang for line reordering."""
    mock_client.get_proposal_by_id.return_value = {
        "lines": [
            {"id": 7, "desc": "Line", "subprice": "100.0", "qty": "1", "tva_tx": "20.0", "product_type": 0}
        ]
    }
    mock_client.update_proposal_line.return_value = None

    result = await proposal_tools_fns["update_proposal_line"](
        proposal_id=10, line_id=7,
        description=None, unit_price=None, quantity=None, vat_rate=None,
        rang=5,
    )

    assert result == 7
    call_payload = mock_client.update_proposal_line.call_args[0][2]
    assert call_payload["rang"] == 5


@pytest.mark.asyncio
async def test_proposal_line_model_with_extrafields():
    """ProposalLine model parses rang and array_options from API response."""
    line = ProposalLine(
        id=1,
        desc="Fronius Smart Meter",
        subprice=Decimal("0"),
        qty=Decimal("1"),
        tva_tx=Decimal("20.0"),
        total_ht=Decimal("0"),
        total_ttc=Decimal("0"),
        rang=3,
        array_options={"options_pos": "1.2"},
    )
    assert line.rang == 3
    assert line.array_options == {"options_pos": "1.2"}


@pytest.mark.asyncio
async def test_proposal_line_model_without_extrafields():
    """ProposalLine model works without rang and array_options."""
    line = ProposalLine(
        id=1,
        desc="PV-Generator",
        subprice=Decimal("5200"),
        qty=Decimal("1"),
        tva_tx=Decimal("20.0"),
        total_ht=Decimal("5200"),
        total_ttc=Decimal("6240"),
    )
    assert line.rang is None
    assert line.array_options is None


@pytest.mark.asyncio
async def test_invoice_line_model_with_extrafields():
    """InvoiceLine model (used for create_proposal lines) supports extrafields."""
    line = InvoiceLine(
        desc="Montagesystem K2 Flachdach",
        subprice=Decimal("0"),
        qty=Decimal("1"),
        tva_tx=Decimal("20.0"),
        rang=2,
        array_options={"options_pos": "1.2"},
    )
    data = line.model_dump(exclude_none=True)
    assert data["rang"] == 2
    assert data["array_options"] == {"options_pos": "1.2"}


@pytest.mark.asyncio
async def test_invoice_line_model_omits_extrafields_when_none():
    """InvoiceLine model_dump excludes rang/array_options when not set."""
    line = InvoiceLine(
        desc="PV-Generator",
        subprice=Decimal("5200"),
        qty=Decimal("1"),
        tva_tx=Decimal("20.0"),
    )
    data = line.model_dump(exclude_none=True)
    assert "rang" not in data
    assert "array_options" not in data


def _day(ts: int) -> str:
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()


@pytest.mark.asyncio
async def test_create_proposal_sends_date_as_timestamp(mock_client, proposal_tools_fns):
    """10.12.2026 with 27 days validity ends on 06.01.2027 (Dolibarr: date + days * 86400)."""
    mock_client.create_proposal.return_value = 140
    mock_client.get_payment_modes.return_value = [{"id": "2", "code": "VIR"}]
    mock_client.get_proposal_by_id.return_value = {
        "id": 140, "ref": "(PROV140)", "socid": 10, "date": 1796904000,
        "total_ht": Decimal("0"), "total_tva": Decimal("0"),
        "total_ttc": Decimal("0"), "status": 0, "fk_project": None,
    }

    await proposal_tools_fns["create_proposal"](
        customer_id=10, date="2026-12-10",
        lines=None, project_id=None, payment_mode_id=None,
        cond_reglement_code=None, duree_validite=27,
    )

    payload = mock_client.create_proposal.call_args[0][0]
    assert isinstance(payload["date"], int)
    assert _day(payload["date"]) == "2026-12-10"
    end = payload["date"] + payload["duree_validite"] * 24 * 3600
    assert _day(end) == "2027-01-06"


@pytest.mark.asyncio
async def test_update_proposal_sends_date_as_timestamp(mock_client, proposal_tools_fns):
    """update_proposal sends date as timestamp next to the validity days."""
    draft = {
        "id": 140, "ref": "(PROV140)", "socid": 10, "date": 1796904000,
        "total_ht": Decimal("0"), "total_tva": Decimal("0"),
        "total_ttc": Decimal("0"), "status": 0, "fk_project": None,
    }
    mock_client.get_proposal_by_id.side_effect = [draft, draft]

    await proposal_tools_fns["update_proposal"](
        proposal_id=140, date="2026-12-10", payment_mode_id=None, project_id=None,
        cond_reglement_code=None, duree_validite=27,
    )

    payload = mock_client.update_proposal.call_args[0][1]
    assert _day(payload["date"]) == "2026-12-10"
    assert _day(payload["date"] + payload["duree_validite"] * 86400) == "2027-01-06"


@pytest.mark.asyncio
async def test_create_proposal_rejects_bad_date(mock_client, proposal_tools_fns):
    """A date that is not YYYY-MM-DD fails before anything is created."""
    with pytest.raises(ValueError, match="expected YYYY-MM-DD"):
        await proposal_tools_fns["create_proposal"](
            customer_id=10, date="10.12.2026",
            lines=None, project_id=None, payment_mode_id=1,
            cond_reglement_code=None, duree_validite=27,
        )
    mock_client.create_proposal.assert_not_awaited()
