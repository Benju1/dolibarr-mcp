# Changelog

All notable changes to the Dolibarr MCP Server are documented here. The project
follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html) and adopts the
[Keep a Changelog](https://keepachangelog.com/en/1.0.0/) format.

## [Unreleased]

### Changed
- `add_payment_to_invoice` derives the bank account from the payment mode when `account_id` is omitted: cash (`LIQ`) goes to the only open cash account, other modes to the only open non-cash account, closed accounts are ignored. Ambiguous cases abort with the list of open accounts (ID and type). JAG-188
- `update_invoice` sets the due date again when the invoice date or the payment terms change, as the Dolibarr web interface does. JAG-251

### Added
- Invoice results contain the due date (`date_lim_reglement`) and the payment terms code (`cond_reglement_code`). JAG-251

### Fixed
- `create_invoice` and `update_invoice` send the invoice date as a timestamp. With a date string Dolibarr calculated the due date 1970-01-02. JAG-251
- `update_invoice` returns the invoice ID. It reported an output validation error although the change was saved. JAG-251

## [1.2.0] - 2026-02-22

### Added
- Invoice line items in `get_invoice_by_id` responses via new `InvoiceLineResult` model ([#4](https://github.com/Benju1/dolibarr-mcp/issues/4))
- `search_invoices` tool with server-side filtering by customer ID and status using USF syntax ([#5](https://github.com/Benju1/dolibarr-mcp/issues/5))
- Pagination support (`page` parameter) for `get_invoices` ([#6](https://github.com/Benju1/dolibarr-mcp/issues/6))
- Proposal line items in `get_proposal_by_id` responses by adding `lines` field to `ProposalResult` ([#7](https://github.com/Benju1/dolibarr-mcp/issues/7))
- Test suite for new features (`tests/test_new_features.py`, 16 tests)
- `pytest` and `pytest-cov` as uv dev dependencies

### Technical Details
- `InvoiceLineResult` model with fields: id, desc, qty, subprice, total_ht/tva/ttc, tva_tx, product_type/ref/label, fk_product
- `InvoiceResult.lines` and `ProposalResult.lines` are `Optional[list]` so list endpoints (without lines) and detail endpoints (with lines) share the same model
- `search_invoices` client method uses `sortfield=t.rowid` / `sortorder=DESC` for newest-first results

## [1.1.1] - 2026-02-16

### Fixed
- Accept scientific notation (e.g., `0E-8`, `1.5E-10`) in Decimal fields for invoices, proposals, and products. This fixes FastMCP JSON Schema validation errors when Dolibarr API returns numeric values in exponential format, which can occur in tax calculations, VAT rates, small quantities, and rounding differences. ([#3](https://github.com/Benju1/dolibarr-mcp/issues/3))

### Changed
- Introduced `ScientificDecimal` type that extends Pydantic's `Decimal` with a custom JSON Schema pattern to accept both normal decimals and scientific notation
- Replaced `Decimal` with `ScientificDecimal` in all 17 monetary and numeric fields across `InvoiceResult`, `InvoiceLine`, `ProposalResult`, `ProposalLine`, and `ProductResult` models
- Added comprehensive test suite (`tests/test_scientific_decimal.py`) with 15 tests covering parsing, validation, serialization, and edge cases

### Technical Details
- Maintains full `Decimal` precision for financial calculations (no float conversion)
- JSON Schema regex pattern: `^(?!^[-+.]*$)[+-]?0*\d*\.?\d*([eE][+-]?\d+)?$`
- Backward compatible: all existing tests (98 total) continue to pass

### Added
- Restored README.md and CHANGELOG.md after merge conflicts while preserving the streamlined structure.
- Documented platform-specific setup covering Linux/macOS shells, Windows Visual Studio `vsenv`, and the Docker workflow.

### Changed
- Reconciled feature and tool descriptions so they capture both the detailed ERP coverage and the new documentation bundle layout.
- Clarified configuration guidance around `pydantic-settings`, environment variables, and `.env` files.

### Removed
- Obsolete references to legacy helper scripts and superseded documentation variants that were dropped during the repository cleanup.

## [1.1.0]

### Removed
- Legacy helper scripts, installers, and manual test programs that duplicated the automated test-suite.
- Alternative server implementations (`simple_client`, `standalone_server`, `ultra_simple_server`) in favour of the single `dolibarr_mcp_server`.
- Redundant documentation fragments and variant requirements files that no longer reflected the current project layout.

### Changed
- Rewrote the README to highlight the streamlined structure and provide concise installation/run instructions.
- Clarified that `dolibarr_mcp_server.py` is the definitive MCP entry point.

## [1.1.0]

### Removed
- Legacy helper scripts, installers and manual test programs that duplicated the automated test-suite
- Alternative server implementations (`simple_client`, `standalone_server`, `ultra_simple_server`) in favour of the single `dolibarr_mcp_server`
- Redundant documentation fragments and variant requirements files that no longer reflected the current project layout

### Changed
- Rewrote the README to highlight the streamlined structure and provide concise installation/run instructions
- Clarified that `dolibarr_mcp_server.py` is the definitive MCP entry point

## [1.0.0]

### 🎯 Major Restructuring

This release represents a complete restructuring of the Dolibarr MCP Server with a clean, professional architecture.

### Added
- Professional README.md with comprehensive documentation.
- Structured test suite in `tests/` directory.
- Clean configuration management.
- Docker support for easy deployment.
- Comprehensive CRUD operations for all Dolibarr entities.

### Changed
- Complete repository restructuring with professional tooling and organization.
- Simplified dependencies in requirements.txt.
- Cleaned up package structure in `src/dolibarr_mcp/`.
- Updated pyproject.toml with proper metadata.
- Streamlined .gitignore file.

### Removed
- Outdated prototype assets from the first public release.

### Technical Improvements
- Single, focused MCP server implementation.
- Clean separation of concerns.
- Better error handling.
- Improved logging.
- Async/await architecture throughout.

## [0.5.0]

### Added
- Initial Dolibarr API integration.
- Basic CRUD operations for customers, products, invoices.
- MCP server implementation.
- Docker configuration.

## [0.1.0]
### Added
- Initial project setup.
- Basic repository structure.
- License and documentation.

---

**Note**: Entries prior to v1.0.0 summarise the historical evolution of the project and are retained for context.
