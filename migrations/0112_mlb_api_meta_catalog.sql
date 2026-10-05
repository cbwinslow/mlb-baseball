-- raw.mlb_meta_catalog: the MLB Stats API's enumeration lists ("meta" endpoints such as
-- /api/v1/statTypes or /api/v1/pitchCodes), one row per list entry. Written by
-- mlb_baseball/connectors/mlb_api_datasets.py (dataset `meta_catalog`); the table and its
-- scope index exist up front because concurrent workers never run DDL
-- (openspec/changes/full-source-ingestion, task 1.2). Source page: docs/sources/mlb_api.md.
--
-- Raw layer: every column is text, source values untouched. `item` keeps the whole list
-- entry as JSON text so no source field is lost; `code`, `name` and `description` are the
-- entry's own identifier / label / description fields where it has them, NULL otherwise
-- (the lists use different key names; the parser's key order is in mlb_api_registry.py).
CREATE TABLE IF NOT EXISTS raw.mlb_meta_catalog (
    catalog text,
    position text,
    code text,
    name text,
    description text,
    item text,
    _season text,
    _item text,
    _loaded_at timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE raw.mlb_meta_catalog IS
    'MLB Stats API enumeration lists (statTypes, pitchCodes, gameStatus, ...), one row per entry; _item is the endpoint name; see docs/sources/mlb_api.md';
COMMENT ON COLUMN raw.mlb_meta_catalog.catalog IS 'endpoint path under /api/v1, e.g. highLow/types';
COMMENT ON COLUMN raw.mlb_meta_catalog.position IS 'zero-based position of the entry in the source list';
COMMENT ON COLUMN raw.mlb_meta_catalog.item IS 'the complete source entry as JSON text';
COMMENT ON COLUMN raw.mlb_meta_catalog._season IS 'always NULL: these lists are not seasonal';
COMMENT ON COLUMN raw.mlb_meta_catalog._item IS 'ledger item key (meta.ingestion_item.item_key) that loaded the row';

CREATE INDEX IF NOT EXISTS mlb_meta_catalog_item_idx ON raw.mlb_meta_catalog (_item);
