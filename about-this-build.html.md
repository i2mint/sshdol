# About this build

This documentation was built on **2026-12-29 20:14 UTC** from commit c108944 on branch master, for **sshdol 0.0.17** (from pyproject.toml).

#### NOTE
Nothing suggests a mismatch: the tree was clean at the commit above, and the documented version is the one on PyPI.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | c1089440719f64655b5293fb9fcd9457d8d93612 |
| Branch              | master                                   |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/i2mint/sshdol         |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | i2mint/sshdol                                                                 |
| Run          | 52604471507                                                                   |
| Ref          | refs/heads/master                                                             |
| Event commit | c1089440719f64655b5293fb9fcd9457d8d93612 (in the history of the built commit) |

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

Latest release: 0.0.17, the same as the documented version.

## Reproduce

```bash
git clone https://github.com/i2mint/sshdol && cd sshdol
git checkout c1089440719f64655b5293fb9fcd9457d8d93612
pip install "epythet==0.2.36"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
