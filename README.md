# Morse AI

Morse AI is the news curation project for [Morse Coin](https://github.com/morsecoin-lab/morse-coin). It focuses on amateur radio, Morse code, and telecommunications.

## Development

Install Python 3.12 and uv. Local collection and tests require no credentials.

```sh
uv sync --locked
uv run python -m morse_ai --help
uv run python -m morse_ai --version
```

## Collect news

Run from the repository root. The default sources are ARRL, AMSAT, RSGB, Hackaday's ham radio feed, and NASA's general feed.

```sh
# Collect all five feeds
uv run python -m morse_ai collect

# Select sources and use a separate archive
uv run python -m morse_ai collect --source arrl --source amsat --db data/radio.sqlite3
```

Use `--source` with `arrl`, `amsat`, `rsgb`, `hackaday`, or `nasa`. Repeat the flag to combine sources.

The collector saves metadata in the `articles` table of `data/articles.sqlite3` by default. Each row contains the normalized URL, source, title, publication time in UTC when available, and collection time. Article bodies are discarded. The default archive is ignored by Git.

| Counter | Meaning |
| --- | --- |
| `fetched` | Entries parsed from the feed |
| `new` | Rows added to the archive |
| `duplicates` | Entries whose normalized URL already exists |
| `skipped` | Entries missing a title or usable HTTP(S) link |

Run the same command again to check for new stories. The first entry for each URL is retained across sources and runs. URL matching ignores fragments, UTM parameters, host casing, and default ports. Other query parameters are preserved.

A failed source leaves successful imports intact. The command prints the failure count and exits with status 1 if any source failed. Rerun it to retry.

## Sync to Supabase

Apply `supabase/migrations/018_news_ingestion.sql` from Morse Coin once and provision a login password separately for `morse_news_ingest`. Keep the PostgreSQL connection URI in `NEWS_DATABASE_URL` in the environment or local `.env`. Use the session pooler with the writer account, never an admin account.

```sh
uv run python -m morse_ai sync --db data/articles.sqlite3
```

Sync reads the existing SQLite archive and inserts metadata into `news.articles` over TLS. Batches of 250 share one transaction. Existing URLs are skipped. A failed batch rolls back the import. Collection alone never writes to Supabase.

## Triage headlines with Claude

```sh
# Preview the next five candidates without sending data
uv run python -m morse_ai classify

# Paid request for one headline, after setting ANTHROPIC_API_KEY
uv run python -m morse_ai classify --limit 1 --execute
```

Set `ANTHROPIC_API_KEY` in the environment or local `.env`. Override `ANTHROPIC_MODEL` to select another Claude model with structured output support. Each run selects 1–100 unscored articles, newest first. Only the publisher ID and up to 500 title characters are sent as article data.

The local SQLite `analyses` table records category, relevance, importance, Korean rationale, tags, recommendation, model, prompt version, and successful response token counts. The initial shortlist requires relevance ≥ 70 and importance ≥ 40. Treat scores as editorial suggestions based on headlines alone.

Each valid response is committed separately. Rerunning skips existing URL/model/prompt combinations. A failed request stops the run. After two invalid or incomplete responses for the same URL, model, and prompt version, normal runs skip that article. Preview these articles with `classify --retry-failed` and add `--execute` for a paid retry. The local `analysis_failures` table retains cumulative failed attempts and returned token usage even after a successful retry. Avoid concurrent runs on one archive to prevent duplicate charges. By default, `sync` transfers only article metadata.

### Sync classifier results

Apply `supabase/migrations/019_news_analyses.sql` from Morse Coin after migration 018. Run classification first to initialize the local analysis table.

```sh
uv run python -m morse_ai sync --analyses
```

This imports articles first, then successful analyses from the same SQLite snapshot. Both writes commit together. The writer can insert new results but cannot read or replace them. Each URL, model, and prompt version combination is stored once. Failed attempts and their token counts stay local. This command makes no Claude requests.

## Sync private drafts

Apply `029_news_summaries.sql` from morse-coin after the article migration, then run
`uv run python -m morse_ai sync --summaries`. Add `--analyses` to include classifications
in the same transaction. This sends article metadata, Korean and/or English drafts,
source type, body length, generation identifiers, timestamp and token counts.
Raw bodies and failed drafts stay local. A bilingual response counts once.
Older archives default to RSS. Repeated imports skip existing URL/model/prompt keys.
This command makes no AI calls and does not publish drafts.

## Draft Korean and English summaries

```sh
uv run python -m morse_ai summarize --limit 10
uv run python -m morse_ai summarize --source rsgb --limit 1 --execute
uv run python -m morse_ai summarize --saved --language ko --limit 10
uv run python -m morse_ai summarize --saved --language en --limit 10
```

Choose `--language ko`, `en`, or `both` (default). New bilingual drafts use one Claude request per article. When a Korean draft already exists for the same model, only English is requested. Use `--saved` for offline reading without API charges. This displays available translations only. Existing SQLite archives keep Korean text in `summary` and gain a nullable `summary_en` column.

Run after classification. Preview fetches public feeds without calling Claude. Only the latest recommended articles still in the feed with a publisher content field of at least 200 cleaned characters qualify. Feed excerpts are excluded. The shortest eligible bodies are selected first.

With `--execute`, Claude receives the source ID, headline and first 12,000 body characters (1 article by default, maximum 20). Check source permissions before sending content. Review drafts against their original links before publishing. The CLI prints drafts and stores them in local SQLite `summaries` with the URL, model, prompt version, original character count and usage. No body is persisted. Truncated inputs have `body_chars > 12000`. Invalid returned drafts are recorded with a null summary. Repeat runs skip recorded URL/model/version combinations, including invalid drafts. Run one process per archive. Summaries stay local.

### When the feed lacks full text

Automatic summary collection skips ARRL pending permission. This applies to summaries only. See [ARRL copyright](https://www.arrl.org/copyright).

For material you have permission to send to Claude, create a UTF-8 JSONL file in the Git-ignored `data/` directory. Use `true` only after verifying permission. The flag records your decision and does not grant rights. Example with an inactive record:

```json
{"url":"https://example.org/news/1","kind":"text/plain","body":"Replace with approved full text.","ai_authorized":false}
```

```sh
uv run python -m morse_ai summarize --authorized-bodies data/bodies.jsonl --limit 10
```

This mode reads only the specified file. It never visits supplied URLs or fills the remaining quota with RSS content. Use one record per line (up to 2 MB) with plain text or `text/html`. Unapproved, unmatched, non-recommended, short and already processed items are skipped. Invalid records or duplicate normalized URLs stop the run before any paid request. Review the preview before adding `--execute`. Language and source filters still apply. SQLite records `body_source` as `local` or `rss`. Manage the original file separately.

## Estimate Claude costs

```sh
uv run python -m morse_ai costs
uv run python -m morse_ai costs --details --db data/articles.sqlite3
```

The report reads SQLite without contacting Claude or Supabase. It combines summary calls, successful analyses and recorded failed attempts across prompt versions. Details group costs by URL and model. The average divides total estimated spend by distinct article URLs.

The [standard Claude rates](https://platform.claude.com/docs/en/about-claude/pricing) used for Sonnet 5.6 are USD 2 per million input tokens and USD 10 per million output tokens. These rates are applied to all recorded usage. Models without a configured rate are listed separately and excluded from the priced subtotal. Estimates exclude cache charges, discounts, taxes, and any usage missing from the local archive.

## Checks

Tests use local fixtures, mocked HTTP responses, and in-memory SQLite databases. No live feeds are required.

```sh
uv run ruff format --check .
uv run ruff check .
uv run mypy src tests
uv run pytest
```

## Roadmap

1. Evaluate headline ranking and translate reviewed summaries with source references.
2. Send drafts to Morse Coin for human review before publication.

Keep credentials in a local `.env` file. Use synthetic fixtures in tests.

## Shared AI request limits

Apply morse-coin migration 033 after 018, 019 and 029. Use the limited news writer.
Run these steps with the same SQLite archive. Preview without --execute first.

~~~sh
uv run python -m morse_ai sync --analyses
uv run python -m morse_ai classify --cloud --limit 30
uv run python -m morse_ai summarize --cloud --limit 5
~~~

For paid runs append --execute to the AI commands. Sync successful classifications
before summarizing and run sync --summaries afterwards. Keep the archive until sync succeeds.
For a fresh collection with no analyses table, run plain sync first.
Cloud checks skip URLs already analyzed across model versions and request only missing
summary languages. They do not download prior results into an empty archive.

Only --cloud executions reserve calls. The shared daily caps reset at midnight in Seoul:
30 headline calls and 5 summary calls (both languages together count once).
Preview checks eligibility without consuming slots. These are request limits, not USD caps.
Local commands without --cloud remain independent. No automatic SDK retries.

Reservations persist across days for deduplication, even after errors. If interrupted,
check provider usage and local results first, then retry sync if possible. If no result
can be recovered, an operator must review the specific news.ai_requests row before
manually removing it for a paid retry. Wait until the next KST day to preserve today's count.
Never remove reservations while a worker might still be processing them.

## Scheduled Lambda entry point

Handler: morse_ai.pipeline.handler. Apply migrations 033 and 034 first.
By default the handler returns disabled. Invocation payloads cannot enable paid work.
Set MORSE_PIPELINE_ENABLED=true only for an authorized live run.
Lambda sets AWS_LAMBDA_FUNCTION_NAME. On each enabled invocation the handler reads
two SecureString parameters from Parameter Store in ap-northeast-2 with decryption:
- /morse-ai/production/NEWS_DATABASE_URL
- /morse-ai/production/ANTHROPIC_API_KEY

Grant the execution role ssm:GetParameters on those two parameter ARNs.
Do not package .env or configure raw secrets in the Lambda console.
Missing, blank or unencrypted parameters stop the invocation before collection.
Local execution continues to use environment variables. Use a dedicated function and writable temporary
storage. Allow more than two minutes for the function. No AWS resources are provisioned here.

The worker syncs collected metadata, classifies up to 30 articles, syncs analyses,
then checks the latest recommendations for archived URLs and requests up to five
summaries, subject to shared daily reservations. Only publisher RSS bodies allowed
by the editor are used. Missing languages can be filled on a later invocation.

Committed SQLite results are synced after each AI stage even when a stage fails.
A warm retry first syncs the previous archive. Feed failures are reported after
processing available sources. The worker checks for 120 seconds remaining before
starting AI calls. This does not guarantee recovery from a hard timeout. Temporary
storage may disappear between invocations. Review outstanding reservations manually
if a worker terminates before its results reach Supabase.

Apply migration 035 before running the Lambda handler. It checks time again after
reserving and cancels only its own unsent reservation on timeout. A provider
timeout after dispatch still counts. If cancellation fails, review the reservation
manually as described above.

### Console upload

Run uv run --locked python scripts/build_lambda.py. Upload dist/morse-ai-lambda.zip
to Python 3.12 x86_64 in Seoul. Use morse_ai.pipeline.connection_check as the first
handler with an empty test event and MORSE_PIPELINE_ENABLED=false. This reads both
SecureString settings and checks the database writer identity and recommendation
lookup. It does not validate the Claude key against the provider or call any model.
After a connected result, switch to morse_ai.pipeline.handler and verify disabled
before authorizing live processing. Do not attach a schedule during these checks.

### GitHub Actions deployment

CI builds and imports the locked ZIP on Linux. PRs cannot run the deploy job.
Pushes to main and manual CI runs on main deploy after verification only when
the repository variable AWS_LAMBDA_DEPLOY_ROLE_ARN is set.

1. Protect main and require review of workflows and production code. The deploy role
   can replace code running with the Lambda execution role's privileges.
2. In IAM add the GitHub OpenID Connect provider if absent. Use
   https://token.actions.githubusercontent.com and audience sts.amazonaws.com.
3. Replace ACCOUNT_ID in both templates with the AWS account hosting Lambda.
   Create a separate role named morse-ai-github-deploy using
   [the trust policy](infra/github-trust.json) as the custom trust policy and
   [the permissions policy](infra/github-permissions.json) as an inline policy.
   The subject uses this repository's immutable GitHub IDs. Recheck after transfers.
4. Under Settings → Secrets and variables → Actions → Variables, set
   AWS_LAMBDA_DEPLOY_ROLE_ARN to the new role ARN. No static AWS keys are needed.
5. Run CI manually on main and check the deploy job. The scheduler must target the
   unqualified function or $LATEST. The workflow verifies the ZIP digest without
   invoking Lambda, publishing a version or changing the handler, schedule or secrets.

Remove the variable to pause subsequent deployments. Revert the offending commit
through a reviewed PR to rebuild the previous code. ZIP artifacts expire after three days.
