# Stock Research & Portfolio

Enable **Stock Research & Portfolio** in Papyrus's **Tools → Plugin Manager**.
Open its dock from the tools menu, or right-click a workspace canvas and choose
**Add Stock Position…**. A project must be open.

## Configure providers

- In **Tools → Plugin Manager → Settings — Stock Research & Portfolio**,
  enable internet access. Use **Get a Twelve Data API key**, verify your
  account email, and paste the dashboard key into the masked **Twelve Data API
  key** field. Saving applies the settings to new requests.
- Set **SEC User-Agent** to your name or organization and an email address
  you control, such as `Jane Research jane@example.com`. The settings link
  opens the SEC's guidance. Public EDGAR uses the contact header for access.
- Papyrus saves these settings in the local user profile. An explicitly saved
  quote field takes precedence over an existing `TWELVEDATA_API_KEY` environment
  variable.
- Without a quote key, the deterministic **mock/offline** series demonstrates
  chart and watch behavior. Holding valuations are withheld for mock prices.
  The quote cache lifetime defaults to five minutes. Manual refresh requests
  new data and shares in-flight requests across positions in the same instrument.

## Try it

1. Add a holding. Confirm the ticker and exchange, then enter shares, date,
   purchase price and fees. **Use latest quote** requires a fresh market quote.
   The purchase price and first observed price are stored separately.
2. Add a second position for the same instrument and use **Refresh All**. The
   quote and history are shared. **Add Tickers (Bulk)** adds watch positions.
   Portfolio allocation is computed separately for each currency, and is blank
   when a holding in that currency lacks a market valuation.
3. Open **Price chart** on a node to see daily closes, quote observations, and
   purchase and filing dates in the displayed price window. Click a filing
   marker to open the imported source.
4. Open **Filings**. The starter set is the latest 10-K, up to three 10-Qs,
   up to four 8-Ks, and the latest DEF 14A. For older filings, choose a range and
   enter exact form names such as `10-K, 10-K/A`. Imported primary documents
   carry ticker and form tags. The same accession is reused on retry.
5. Use **Earnings Triage** to queue unread filings and a research checklist.
   **SEC Facts** sends the compact raw XBRL table to Data Dock, including
   units, period bounds and filing accessions. Imported filings can be opened
   from a fact's cell provenance.

## Filing extraction

- Imported SEC HTML is indexed with item-aware headings. In **Filings**, select
  a source and choose **Reparse filing signals** or **Open financial tables**.
  Select a stock and run **Extract Filing Signals** from the command palette
  to reparse its local sources. Tag another financial document with a ticker
  already in the portfolio or an explicit tag such as `ticker:ACME`.
- The archive retains primary HTML/text, available EDGAR JSON, filing indexes,
  and selected exhibit bytes. Reparsing uses these local files and the
  project's extracted text. Use the filing import or **SEC Facts** to acquire
  fresh SEC data. Typed exhibit downloads are limited to 25 new files per
  filing per pass.
- Excerpts retain the accession, item code, normalized text spans and source
  lines. Reading List's General search can retrieve them. Contextual people and
  organizations participate in the Entities pass. Financial cues, accounting
  amounts, normalized unit/scale, and claim receipts remain source-linked.
- In Data Dock, select the **Notes** cell and choose **Jump to source**. A linked
  note jumps to its verified source text when the source is present. Rows with
  multiple note references list them all and use the first resolved reference
  for the cell's jump. XBRL flags changes across later filings in the same
  concept, unit, and exact period, including amendments.
- Other plugins can retrieve the project-bound backend with
  `api.get_service("stock_research.filing_extraction")()`. Run
  `reparse()`, `backfill()`, or `claim_receipts()` on a worker. A source tagged
  after import needs Papyrus text extraction for its PDF excerpts. Financial
  table normalization is implemented for HTML and SEC Company Facts.

Stock tables live in the local project database. Papyrus Pack exports omit the
quote cache. A local project file copy includes its plugin tables. Position
values use the entered transaction currency and shares. Broker CSV import,
transaction editing, corporate action adjustments, currency conversion and
frozen portfolio exports are outside this example.

## Provider references

- [Twelve Data API documentation](https://twelvedata.com/docs)
- [SEC EDGAR APIs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)
- [SEC fair access and User-Agent guidance](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)
