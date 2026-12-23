# For AI agents

`sshdol` ships artifacts for coding agents alongside its code. This page lists
them, says where each lives in the repository, and points at the
machine-readable copies of this documentation.

## Instruction files

Files agents read before working in this repository.

- [`.github/copilot-instructions.md`](https://github.com/i2mint/sshdol/tree/HEAD/.github/copilot-instructions.md): read by GitHub Copilot

## Machine-readable documentation

This site publishes the same documentation in forms that fit an agent’s context window:

- [`llms.txt`](https://i2mint.github.io/sshdol/llms.txt): an index of every page with a one-line description ([llms.txt](https://llmstxt.org) format)
- [`sshdol.md`](https://i2mint.github.io/sshdol/sshdol.md): the whole documentation as one Markdown file
- `<page>.html.md`: a rendered Markdown twin of every page, advertised from each page’s `<head>` with `<link rel="alternate" type="text/markdown">`
- [`objects.inv`](https://i2mint.github.io/sshdol/objects.inv): the Sphinx inventory: a symbol-to-URL index (`sphobjinv convert plain objects.inv -`)
