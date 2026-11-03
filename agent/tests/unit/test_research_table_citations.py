"""Every Markdown table data row must carry its own outer citation."""
import pytest

from deep_research.report_content import ReportContent


@pytest.mark.parametrize('leading_pipe', [False, True])
def test_each_table_data_row_needs_its_own_citation(leading_pipe):
    table = 'Module | Status\n--- | ---\nAlpha | Completed [1]\nBeta | Completed'
    if leading_pipe:
        table = '\n'.join('| ' + line + ' |' for line in table.splitlines())
    body = '## Summary\n\n' + table
    assert ReportContent._uncited_factual_blocks(body) == [table]
    assert not ReportContent._uncited_factual_blocks(body.replace('Beta | Completed', 'Beta | Completed [1]'))
