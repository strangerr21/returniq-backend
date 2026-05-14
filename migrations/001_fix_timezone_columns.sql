-- Migration: 001_fix_timezone_columns.sql
-- Purpose: Convert all TIMESTAMP WITHOUT TIME ZONE columns to TIMESTAMP WITH TIME ZONE
-- Safe: USING clause preserves existing data by treating stored values as UTC
-- Run once against the local ai_returns database

BEGIN;

-- uploads.uploaded_at
ALTER TABLE uploads
    ALTER COLUMN uploaded_at TYPE TIMESTAMP WITH TIME ZONE
    USING uploaded_at AT TIME ZONE 'UTC';

-- reviews.review_date
ALTER TABLE reviews
    ALTER COLUMN review_date TYPE TIMESTAMP WITH TIME ZONE
    USING review_date AT TIME ZONE 'UTC';

-- reviews.created_at
ALTER TABLE reviews
    ALTER COLUMN created_at TYPE TIMESTAMP WITH TIME ZONE
    USING created_at AT TIME ZONE 'UTC';

-- analyzed_reviews.created_at
ALTER TABLE analyzed_reviews
    ALTER COLUMN created_at TYPE TIMESTAMP WITH TIME ZONE
    USING created_at AT TIME ZONE 'UTC';

-- dashboard_snapshots.created_at
ALTER TABLE dashboard_snapshots
    ALTER COLUMN created_at TYPE TIMESTAMP WITH TIME ZONE
    USING created_at AT TIME ZONE 'UTC';

-- issue_clusters.created_at
ALTER TABLE issue_clusters
    ALTER COLUMN created_at TYPE TIMESTAMP WITH TIME ZONE
    USING created_at AT TIME ZONE 'UTC';

COMMIT;
