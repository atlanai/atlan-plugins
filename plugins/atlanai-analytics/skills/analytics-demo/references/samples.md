# The demo samples

One section per sample, read right after the person picks it and again at each later moment
for its facts. A sample's data lives in this skill's `assets/<sample>/`.

## Fixit & Co., the builder's yard (`yard`)

The demo is `yard`. It lives in this skill's `assets/yard/`; `source add --sample yard` sets up its working folder, loads and reads it.

### The welcome

The welcome is the text of the "Ready to build?" question, as [the tour rules](tour.md)
describe. Send these lines as the question, whole and as written, with their line breaks
and leading spaces. The fence only marks the lines; it is not part of the question. Do not
also print the welcome as a reply before the question.

```
I'll build a job profit agent for Fixit & Co., a made-up building
firm. You ask it about Fixit's jobs in plain English, such as which
jobs lost margin and why, and it shows how it worked out each number.

To build it, I read Fixit's dashboard and the questions its analysts
asked before. From them I write down how Fixit works out each number
it cares about, such as gross margin: each one is a metric. I check
every number on Fixit's data before your agent uses it. Then I
suggest questions to ask. I build one on your own data the same way,
from your dashboards.

What you're working with:
  Dashboard      Power BI, 6 tiles: 4 metrics (gross margin, rework
                 cost, material waste, late jobs) and 2 charts
                 (margin by job, rework by crew member)
  Data           10 jobs (July to October 2026), 8 crew and machines,
                 746 work logs, 51 material orders, 11 snags
  Past queries   110 past queries from Fixit's analysts

  Steps          1. Choose the sources
                 2. Build your context: the metrics, and past
                    questions saved with their queries
                    (about 13 min)
                 3. Choose where to store your context
                 4. Ask your agent a question
                 5. Build a dashboard (optional)

About 15 minutes. The data is made up. I add two folders here and
change none of your files.
See the firm first:
https://atlanai.github.io/analytics-agent-accelerator/yard-tour/

Ready to build?
```

### Facts for the later moments

| Fact | Value |
| --- | --- |
| Firm | Fixit |
| Agent | job profit agent |
| Tour | https://atlanai.github.io/analytics-agent-accelerator/yard-tour/ |
| Working folder | `.atlan-analytics/demo/yard/` |
| Dashboard | a Power BI dashboard with 6 tiles: 4 metrics and 2 charts |
| Tiles | gross margin, rework cost, material waste, late jobs; charts of gross margin by job and rework cost by crew member |
| Past queries | 110 |
| Data tables | 5 |
| Focus to record | Job margin |
| Purpose to record | Build a job profit agent that answers which jobs lost margin and why |
| What a metric is, by example | one number Fixit cares about, such as gross margin, with one definition for working it out |
| Why build them | Margin says which job lost money. Labour, materials, rework and late jobs say why. |
| What the agent can answer | Questions about job margin, rework, material waste and late jobs |

The dashboard to offer at the end is named `fixit-job-profit-dashboard.html`.

## Ticketfuddle, the box office (`box-office`)

The demo is `box-office`. It lives in this skill's `assets/box-office/`; `source add --sample box-office`
sets up its working folder, loads and reads it.

### The welcome

The welcome is the text of the "Ready to build?" question, as [the tour rules](tour.md)
describe. Send these lines as the question, whole and as written, with their line breaks
and leading spaces. The fence only marks the lines; it is not part of the question. Do not
also print the welcome as a reply before the question.

```
I'll build a ticket fees agent for Ticketfuddle, a made-up ticketing
firm. You ask it about Ticketfuddle's sales and fees in plain English,
such as how much of what fans paid went on fees and why, and it shows
how it worked out each number.

To build it, I read Ticketfuddle's dashboard and the questions its
analysts asked before. From them I write down how Ticketfuddle works
out each number it cares about, such as gross sales: each one is a
metric. I check every number on Ticketfuddle's data before your agent
uses it. Then I suggest questions to ask. I build one on your own
data the same way, from your dashboards.

What you're working with:
  Dashboard      Tableau, 7 tiles: 4 metrics (gross sales, fees as a
                 share of what fans paid, net fee revenue,
                 sell-through) and 3 charts (gross sales by month,
                 fee income by type, sell-through by event)
  Data           6 venues, 45 shows (July 2025 to December 2026),
                 6,911 orders, 15,327 tickets, 509 refunds,
                 10,760 gate scans
  Past queries   75 past queries from Ticketfuddle's analysts, run
                 756 times, asking 68 different questions

  Steps          1. Choose the sources
                 2. Build your context: the metrics, and past
                    questions saved with their queries
                    (about 5 min)
                 3. Choose where to store your context
                 4. Ask your agent a question
                 5. Build a dashboard (optional)

About 15 to 20 minutes. The data is made up. I add two folders here
and change none of your files.
See the firm first:
https://atlanai.github.io/analytics-agent-accelerator/box-office-tour/

Ready to build?
```

### Facts for the later moments

| Fact | Value |
| --- | --- |
| Firm | Ticketfuddle |
| Agent | ticket fees agent |
| Tour | https://atlanai.github.io/analytics-agent-accelerator/box-office-tour/ |
| Working folder | `.atlan-analytics/demo/box-office/` |
| Dashboard | a Tableau workbook with 7 tiles: 4 metrics and 3 charts |
| Tiles | gross sales, fees as a share of what fans paid, net fee revenue, sell-through; charts of gross sales by month, fee income by type and sell-through by event |
| Past queries | 75 distinct, over 756 runs, asking 68 different questions |
| Data tables | 10 |
| Focus to record | Ticket fees |
| Purpose to record | Build a ticket fees agent that answers how much of what fans paid went on fees and why |
| What a metric is, by example | one number Ticketfuddle cares about, such as fees as a share of what fans paid, with one definition for working it out |
| Why build them | The fee share says how much went on fees. Gross sales, net fee revenue and sell-through say what moved it. |
| What the agent can answer | Questions about gross sales, fees, net fee revenue and sell-through |

Amounts are in US dollars. Customer records hold names, email addresses, phone numbers,
dates of birth and card details: never show any of them, in a sample, a check or an answer.
Acts and venues may be named.

The dashboard to offer at the end is named `ticketfuddle-fees-dashboard.html`.
