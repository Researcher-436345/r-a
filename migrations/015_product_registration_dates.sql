-- Обычная регистрация и первый вход по заранее выданному доступу задают день 0.
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE OR REPLACE VIEW analytics_product_users AS
SELECT id, created_at, created_at AS registered_at
FROM users
WHERE NOT is_test
  AND lower(split_part(email, '@', 2)) NOT IN ('odyssey.test', 'example.com')

UNION ALL

-- Проверки при выдаче и восстановлении доступа тоже оставляют сессии.
-- Обновление токена копирует User-Agent и имеет более позднюю дату.
SELECT u.id, u.created_at, min(s.created_at) AS registered_at
FROM users u
JOIN auth_sessions s ON s.user_id = u.id
WHERE NOT u.is_test
  AND lower(split_part(u.email, '@', 2)) = 'odyssey.test'
  AND s.user_agent ILIKE 'Mozilla/%'
  AND s.user_agent NOT ILIKE '%Headless%'
GROUP BY u.id, u.created_at;

-- После первого входа служебные действия до выдачи доступа остаются за пределами отчётов.
CREATE OR REPLACE VIEW analytics_product_events AS
SELECT e.* FROM analytics_events e
JOIN analytics_product_users u ON u.id = e.user_id
WHERE u.registered_at = u.created_at OR e.occurred_at >= u.registered_at;

CREATE OR REPLACE VIEW analytics_product_projects AS
SELECT p.* FROM analytics_projects p
JOIN analytics_product_users u ON u.id = p.user_id
WHERE u.registered_at = u.created_at OR p.created_at >= u.registered_at;

COMMIT;
