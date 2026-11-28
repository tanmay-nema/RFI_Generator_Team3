-- Apply after 002_create_rfi_records.sql. Safe to run more than once.
-- Preserves the exact Team 2 JSON input and the generated HTML RFI draft.
ALTER TABLE public.rfi_records
    ADD COLUMN IF NOT EXISTS team2_input_payload JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE public.rfi_records
    ADD COLUMN IF NOT EXISTS rfi_html TEXT;
