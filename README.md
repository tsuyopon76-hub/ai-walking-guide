# AI Walking Guide

## Overview

A reusable local walking-guide sample that combines public map data, terrain context, and evidence-limited explanations.

## Features

- Configurable place search and route candidates
- Public sample data for repeatable tests
- Optional external API adapters with local-only runtime files

## Architecture

Source code and tests live in this repository. Sample data is under `sample-data/`; cache, logs, output, and optional configuration use portable runtime paths outside the repository.

## Requirements

Python 3.11 or newer and the packages in `requirements.txt`.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Usage

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\run.bat
```

The default configuration uses the fictional `Example Region` sample. No personal location or account data is required.

## Data / Privacy

Do not commit real addresses, exact private coordinates, usage history, credentials, API keys, cookies, logs, caches, databases, or generated outputs. Public points of interest are acceptable only when they are genuinely public information.

## Sample

`sample-data/` contains fictional roads, place names, terrain features, and source references. Replace it only with independently reviewed public data when extending the sample.

## Status

The sample release is independently tested and intentionally separate from any private development checkout.
