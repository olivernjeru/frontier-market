# Examples

Three short scripts, each a question about one of FME's rules. Each runs the same
simulated year more than once, with only that rule changed, and prints what moved.

| Script | The rule | What it compares |
| :--- | :--- | :--- |
| `settlement_cycle.py` | The settlement cycle | T+3, T+2 and T+1: orders, fills and each seat's final equity |
| `short_selling.py` | The securities lending market | Lending off and on, for the default seats and then with two long-short funds: fills, refused short sales and the names the funds are short in |
| `fee_change.py` | The exchange's transaction fee | The shipped fee schedule and a copy with the fee halved: fills, and each seat's final equity and shares bought |

Every run starts on 2 January 2024, lasts 252 trading days and uses seed 7, so the
world, its prices and the default seats are the same in each. Each script ends with
what it cannot show.

## Running them

From the repository's root, after installing the package (`python -m pip install .`):

```bash
python examples/settlement_cycle.py
python examples/short_selling.py
python examples/fee_change.py
```

A simulated year takes a few seconds on a laptop; the three scripts make nine runs.

## The notebook

`frontier_market_examples.ipynb` runs the three examples in order, after a cell that
installs this version of frontier_market from PyPI; the repository's README links to it
in Google Colab. It is built from the scripts and never edited by hand:

```bash
python examples/build_notebook.py           # rewrite the notebook from the scripts
python examples/build_notebook.py --check   # write nothing; exit 1 if it is stale
```

The notebook stores no outputs. Its install line and its Colab link name the version in
`frontier_market/__init__.py`, so a new version needs a rebuild, and a test fails until
it is done.

## How the files fit together

- **One copy of the code.** Each script is plain Python in the "percent" cell format:
  a line `# %% [markdown]` starts a text cell, written as comment lines, and a line
  `# %%` starts a code cell. Python reads both markers as comments, so each script
  runs as it is.
- **One notebook from the scripts.** `build_notebook.py` splits each script at its
  markers, takes the comment marker (`#` and one space) off each text line, and writes
the cells after an
  introduction and the install cell. It refuses a script it would show wrongly: text
  before the first marker, a line in a text cell that is not a comment, a marker with
  anything after it, or an empty cell.
- **Tested.** `tests/test_examples.py` runs each script and checks what its text says,
  for example that a shorter cycle sends more orders and that every short position
  left open with lending is in an index name. It also runs `build_notebook.py --check`
  and checks the notebook's version. A change to the simulator that breaks an example,
  or makes its text untrue, fails the suite.
