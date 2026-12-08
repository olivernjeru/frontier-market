"""The stylized-fact validation report runs end to end from its command line."""

from __future__ import annotations

import json
import sys

import pytest

from frontier_market.synthetic import validation_report


@pytest.mark.slow
def test_the_command_line_writes_only_json_and_markdown(tmp_path, monkeypatch, capsys):
    """The report writes its JSON and its markdown table and nothing else: the
    figures are ``frontier_market.viz.plot_stylized_facts``'s job, so the report
    needs no plotting library and never changes the caller's plotting setup."""
    monkeypatch.setattr(sys, "argv", [
        "validation_report", "--seeds", "0", "--securities", "10", "--days", "40",
        "--out", str(tmp_path)])
    validation_report._main()

    printed = capsys.readouterr().out.splitlines()
    assert printed[0].startswith("all_facts_pass_every_seed=")
    assert printed[-1] == f"report -> {tmp_path}/validation_report.md"
    saved = json.loads((tmp_path / "validation_report.json").read_text())
    assert saved["config"] == {"seeds": [0], "n_securities": 10, "n_days": 40}
    assert saved["aggregate"], "the report measured no stylized fact"
    assert isinstance(saved["all_facts_pass_every_seed"], bool)
    assert (tmp_path / "validation_report.md").read_text().startswith("# Stylized-fact")
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "validation_report.json", "validation_report.md"]
