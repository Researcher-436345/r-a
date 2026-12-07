-- Гостевые браузеры и события хранятся отдельно от учётных записей.
BEGIN;

ALTER TABLE analytics_settings ADD COLUMN guests_started_at timestamptz NOT NULL DEFAULT now();

CREATE TABLE analytics_guests (
    id uuid PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    is_test boolean NOT NULL DEFAULT false
);

CREATE TABLE analytics_guest_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    guest_id uuid NOT NULL REFERENCES analytics_guests(id) ON DELETE CASCADE,
    action_id uuid NOT NULL,
    session_id uuid,
    paper_id uuid,
    result_id uuid,
    event_type varchar(32) NOT NULL CHECK (event_type IN (
        'page_viewed', 'paper_opened', 'result_viewed', 'result_copied',
        'action_started', 'action_finished'
    )),
    producer varchar(8) NOT NULL CHECK (producer IN ('server', 'client')),
    feature varchar(24) NOT NULL DEFAULT '' CHECK (feature IN ('', 'summary', 'translation', 'chat', 'explanation', 'search', 'deep_research')),
    outcome varchar(16) NOT NULL DEFAULT '' CHECK (outcome IN ('', 'success', 'failed', 'cancelled', 'waiting')),
    cache_hit boolean NOT NULL DEFAULT false,
    locale varchar(8) NOT NULL DEFAULT 'unknown' CHECK (locale IN ('ru', 'en', 'unknown')),
    device varchar(8) NOT NULL DEFAULT 'unknown' CHECK (device IN ('mobile', 'desktop', 'unknown')),
    source varchar(16) NOT NULL DEFAULT 'other' CHECK (source IN ('feed', 'search', 'library', 'reader', 'other')),
    occurred_at timestamptz NOT NULL DEFAULT now(),
    received_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(guest_id, action_id, event_type)
);
CREATE INDEX analytics_guest_events_activity ON analytics_guest_events(guest_id, occurred_at);
CREATE INDEX analytics_guest_events_period ON analytics_guest_events(occurred_at, event_type, feature);

CREATE VIEW analytics_product_guests AS
    SELECT id, created_at FROM analytics_guests WHERE NOT is_test;
CREATE VIEW analytics_product_guest_events AS
    SELECT e.* FROM analytics_guest_events e JOIN analytics_product_guests g ON g.id=e.guest_id;

COMMIT;
