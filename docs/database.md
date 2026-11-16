# Airport and runway database (database/, not in git)

The data files are kept local only (about 25 MB). This folder must look like this for
`scripts/airport_database.py` (used by `scripts/parse_events.py`) to find airports and runways:

```
Aerologger\
  database\
    airports.csv              OurAirports airports (required)
    runways.csv               OurAirports runways (required)
    airport-frequencies.csv   optional, not used yet
    airport-comments.csv      optional, not used yet
    navaids.csv               optional, not used yet
    countries.csv, regions.csv optional, not used yet
    README.md, LICENSE        from OurAirports
    airport_index.sqlite      built automatically on first use (gitignored)
```

## Getting the data
Download from OurAirports (public domain, updated daily): https://ourairports.com/data/
- https://davidmegginson.github.io/ourairports-data/airports.csv
- https://davidmegginson.github.io/ourairports-data/runways.csv

Put them in `database\`. To update, just replace the CSV files: the index is rebuilt automatically
when a file's size or date changes.

## Columns used
- `airports.csv`: `ident`, `type`, `name`, `latitude_deg`, `longitude_deg`, `elevation_ft`,
  `iso_country`, `municipality`, `icao_code`, `gps_code` (heliports and balloonports are skipped).
- `runways.csv`: `airport_ident`, `length_ft`, `closed`, `le_ident`, `le_latitude_deg`,
  `le_longitude_deg`, `le_elevation_ft`, `he_ident`, `he_latitude_deg`, `he_longitude_deg`,
  `he_elevation_ft` (runways without both end positions can't be matched to a roll).

Without the folder the parser still runs: the planned SimBrief runway is used as the one flown.
