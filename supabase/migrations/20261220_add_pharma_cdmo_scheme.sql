-- Migration: 20261220_add_pharma_cdmo_scheme.sql
-- Description: Idempotently register the isolated pharma_cdmo scheme in public.schemes.
-- Does NOT modify existing gobardhan/samudra_manthan records or 20261004 migration.

INSERT INTO schemes (scheme_id, name, description, status)
VALUES (
    'pharma_cdmo',
    'Pharma CDMO',
    'Indian CDMO, CRDMO & CMO Intelligence',
    'ACTIVE'
)
ON CONFLICT (scheme_id) DO NOTHING;
