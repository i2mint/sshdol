# About this build

This documentation was built on **2026-12-23 15:48 UTC** from commit 6ca061c on branch master, for **sshdol 0.0.15** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.15) is behind the latest release on PyPI (0.0.16): `pip install sshdol` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 6ca061c0a2ba7859a934dc0bbd6885246a278f03 |
| Branch              | master                                   |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/i2mint/sshdol         |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | i2mint/sshdol                                                                 |
| Run          | 51372967615                                                                   |
| Ref          | refs/heads/master                                                             |
| Event commit | 6ca061c0a2ba7859a934dc0bbd6885246a278f03 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.28  |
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

Latest release: 0.0.16, newer than the documented version (0.0.15).

## Reproduce

```bash
git clone https://github.com/i2mint/sshdol && cd sshdol
git checkout 6ca061c0a2ba7859a934dc0bbd6885246a278f03
pip install "epythet==0.2.28"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
