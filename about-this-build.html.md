# About this build

This documentation was built on **2026-12-29 19:26 UTC** from commit b1d5d93 on branch master, for **sshdol 0.0.16** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.16) is behind the latest release on PyPI (0.0.17): `pip install sshdol` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | b1d5d93d7d39852334529c5dcefa044127a6224a |
| Branch              | master                                   |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/i2mint/sshdol         |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | i2mint/sshdol                                                                 |
| Run          | 52595876185                                                                   |
| Ref          | refs/heads/master                                                             |
| Event commit | b1d5d93d7d39852334529c5dcefa044127a6224a (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.36  |
| Sphinx   | 9.1.1   |
| docutils | 0.22.4  |
| Python   | 3.12.16 |

## Configuration as resolved

|               |                           |
|---------------|---------------------------|
| theme         | auto (Sphinx theme furo)  |
| accent        | #824800                   |
| api_generator | autosummary               |
| ignore        | tests/, scrap/, examples/ |
| agent_outputs | true                      |
| aggregates    | md                        |
| ai_artifacts  | true                      |

## Package on PyPI

Latest release: 0.0.17, newer than the documented version (0.0.16).

## Reproduce

```bash
git clone https://github.com/i2mint/sshdol && cd sshdol
git checkout b1d5d93d7d39852334529c5dcefa044127a6224a
pip install "epythet==0.2.36"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
