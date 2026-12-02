# The demo samples

One section per sample, with the facts each later moment reads. A sample's welcome, the text of
its "Ready to build?" question, is in its `assets/<sample>/demo.json`. A sample's data lives in this skill's `assets/<sample>/`.

## Fixit & Co., the builder's yard (`yard`)

The demo is `yard`. It lives in this skill's `assets/yard/`; `source add --sample yard` sets up its working folder, loads and reads it.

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
