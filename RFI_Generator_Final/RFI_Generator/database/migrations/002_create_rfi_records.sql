-- Migration: Create rfi_records table for Sprint 2 automated RFI persistence
CREATE TABLE IF NOT EXISTS public.rfi_records (
    rfi_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    case_id UUID NOT NULL UNIQUE,
    matched_package_code VARCHAR(50),
    match_status VARCHAR(30) NOT NULL DEFAULT 'uncertain',
    confidence_score NUMERIC(5, 4),
    rfi_status VARCHAR(30) NOT NULL DEFAULT 'uncertain',
    missing_documents JSONB NOT NULL DEFAULT '[]'::jsonb,
    rfi_message TEXT,
    rfi_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_rfi_records_case_id
    ON public.rfi_records (case_id);
