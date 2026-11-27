You are answering a financial research question for an academic benchmark.

<query>
{query}
</query>

## Available Tools

You may use Python (`python3`) and standard shell utilities to perform calculations, as well as the benchmark's primary-source retrieval scripts in `/app/tools/`:

- **SEC EDGAR filings lookup**:
  `python3 /app/tools/edgar_search.py --ticker <TICKER> [--form-type 10-K] [--limit 20]`
- **Web search** (requires `SERP_API_KEY` or `TAVILY_API_KEY`):
  `python3 /app/tools/web_search.py --query "<search terms>" [--max-results 5]`
- **URL fetching (HTML & PDF with optional BM25 retrieval)**:
  `python3 /app/tools/fetch_url.py --url "<URL>" [--query "<focus terms>"] [--max-tokens 6000]`

## Required Outputs

Write BOTH of the following files before finishing:

1. **`/app/output/answer.txt`** — Your concise final answer (typically a single number with units, matching the rounding and format requested by the question). If the question cannot be answered from available public sources, state that explicitly.
2. **`/app/output/derivation.md`** — A complete, self-contained, auditable derivation showing every source used (filing/document and period), exact line-item figures extracted, accounting definitions and assumptions, step-by-step intermediate calculations, and the final answer.

Your submission is graded on both final-answer accuracy and an expert point-weighted derivation rubric. Include every intermediate figure and calculation clearly in `/app/output/derivation.md` so another analyst can independently audit how you reached the final answer.
