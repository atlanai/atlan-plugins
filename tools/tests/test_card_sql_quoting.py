"""A metric's composed statement quotes its aliases the way the card's warehouse reads them.

The warehouse checks run `canonical_statement` as it is. On Databricks a double-quoted word is a
string literal, so `AS "annual_revenue"` failed every metric check there with a syntax error.
"""
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'plugins/atlanai-analytics/skills/metrics-generation/modules/metrics/engine'
sys.path.insert(0, str(ENGINE / 'src'))
from metrics_agent.lib import card_sql  # noqa: E402

SQLGLOT = importlib.util.find_spec('sqlglot') is not None


def card(dialect, **extra):
    return {'dialect': dialect, 'formula': 'SUM(gold.region_yearly_revenue.total_revenue)',
            'output': {'alias': 'annual_revenue'},
            'source': {'table': 'gold.region_yearly_revenue'}, **extra}


class QuotingTest(unittest.TestCase):
    def test_backtick_dialects(self):
        for dialect in ('databricks', 'Databricks', 'spark', 'bigquery', 'mysql'):
            sql = card_sql.canonical_statement(card(dialect))
            self.assertIn('AS `annual_revenue`', sql, dialect)
            self.assertNotIn('"', sql, dialect)

    def test_double_quote_dialects(self):
        for dialect in ('sqlite', 'duckdb', 'snowflake', 'postgres', None):
            sql = card_sql.canonical_statement(card(dialect))
            self.assertIn('AS "annual_revenue"', sql, dialect)

    def test_subquery_source_alias(self):
        sub = {'sql': '(SELECT region, SUM(total_revenue) AS revenue FROM gold.r GROUP BY region)',
               'alias': 'region_totals'}
        self.assertIn(') AS `region_totals`',
                      card_sql.canonical_statement(card('databricks', source=sub)))
        self.assertIn(') AS "region_totals"',
                      card_sql.canonical_statement(card('snowflake', source=sub)))

    def test_quote_characters_are_escaped(self):
        self.assertEqual(card_sql.quote_identifier('a`b', 'databricks'), '`a``b`')
        self.assertEqual(card_sql.quote_identifier('a"b', 'sqlite'), '"a""b"')
        sql = card_sql.canonical_statement(card('snowflake', output={'alias': 'say "hi"'}))
        self.assertIn('AS "say ""hi"""', sql)

    def test_mandatory_filters_unchanged(self):
        sql = card_sql.canonical_statement(card('databricks', mandatory_filters=["region = 'East'"]))
        self.assertTrue(sql.endswith("WHERE  region = 'East'"))

    @unittest.skipUnless(SQLGLOT, 'needs sqlglot')
    def test_databricks_parses_it(self):
        import sqlglot
        sql = card_sql.canonical_statement(card('databricks'))
        tree = sqlglot.parse_one(sql, read='databricks')
        self.assertEqual(tree.selects[0].alias, 'annual_revenue')


if __name__ == '__main__':
    unittest.main()
