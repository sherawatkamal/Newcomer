# pixkind

Print the real format of image files by looking at their contents, not their
names.

## Requirements

- Python 3.14

## Install

```sh
pip install .
```

## Usage

```sh
pixkind samples/dot.gif samples/pixel.jpg
```

This prints one line per file:

```text
samples/dot.gif: gif
samples/pixel.jpg: png
```
