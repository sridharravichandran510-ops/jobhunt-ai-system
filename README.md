# AI-assisted job search system

A local system I built with an AI assistant (Claude) to run a graduate engineering job search across the UK in a structured, measurable way instead of by hand.

It searches job boards and tens of thousands of UK company websites. It removes duplicates, screens every advert against clear rules, ranks the best fits, and sends the shortlist to a Notion dashboard. The AI assistant then reviews the top results and helps write tailored applications.

## What it does

```mermaid
flowchart LR
  A[Job Hunt button<br/>Mac app] --> B[jh daily / weekly]
  B --> C[Job boards<br/>Reed, LinkedIn]
  B --> D[Company register<br/>50k UK engineering firms]
  D --> E[Website finder<br/>verified domain match + search API]
  E --> F[Careers-page scanner]
  C --> G[(Local database<br/>SQLite)]
  F --> G
  G --> H[Rule-based screening<br/>experience, licence, clearance, field]
  H --> I[Fit scoring<br/>skills, region, direct employer]
  I --> J[Shortlist report<br/>HTML]
  I --> K[Notion dashboard]
  J --> L[AI review + tailored CV / cover letter]
```

| Part | File | Role |
|---|---|---|
| Command-line tool | `engine/jh.py` | `daily`, `weekly`, `screen`, `shortlist`, `report`, `selftest`, `notion`, `mark` |
| Rules | `engine/jh_rules.json` | editable title filters, hard-skip rules, fit keywords |
| Database | `engine/jobdb.py` | companies, every advert seen, board runs (incl. blocked), tracker mirror |
| Website finder | `engine/find_websites.py` | guesses company domains and **verifies** them (company number, postcode or name on the page); falls back to a search API |
| Careers scanner | `engine/scan_careers_db.py` | finds careers pages (including common applicant-tracking platforms) and extracts relevant job titles |
| Mac button | `bin/JobHunt.applescript` | one-click menu: daily/weekly search, open reports, self-test |

## Design choices
- **Local first:** all data stays in a SQLite file on the laptop. API keys live in `~/.jobhunt/`, outside the project.
- **Coverage you can measure:** every search run is logged with a *blocked* flag, so gaps get noticed and caught up on (backfill) instead of silently missed.
- **Rules as data:** screening rules sit in JSON, so behaviour changes don't need code changes.
- **Self-test:** `jh selftest` checks the database, each rule (with known positive and negative examples), each data source and each integration before results are trusted.
- **Human in the loop:** the system ranks; a person (with AI help) makes the final decision on every application.

## Results so far
- 50,000+ UK engineering companies indexed by size and region; websites verified for thousands of them.
- Job boards covered by all 361 UK council areas and 47 regions.
- The rule-based screening cut a 470-advert daily feed to a handful of relevant roles.

## Run it
```bash
bin/jh selftest
bin/jh daily --days 1
bin/jh report
```
Requires Python 3 (standard library only). Optional: a Brave Search API key in `~/.jobhunt/brave_key` and a Notion integration key in `~/.jobhunt/notion_key` (with `JH_NOTION_DB` set).

Built by Sridhar Ravichandran (MSc Digital Design and Manufacturing) with Claude as a pair-programming assistant, November 2026.
