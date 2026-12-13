package analytics

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/jackc/pgx/v5/pgxpool"
)

func testDB(t *testing.T) *pgxpool.Pool {
	t.Helper()
	dsn := os.Getenv("ANALYTICS_TEST_DATABASE_URL")
	if dsn == "" {
		t.Skip("ANALYTICS_TEST_DATABASE_URL is not set")
	}
	ctx := context.Background()
	admin, err := pgxpool.New(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	schema := "analytics_test_" + strings.ReplaceAll(uuid.NewString(), "-", "")
	if _, err = admin.Exec(ctx, "CREATE SCHEMA "+schema); err != nil {
		t.Fatal(err)
	}
	config, err := pgxpool.ParseConfig(dsn)
	if err != nil {
		t.Fatal(err)
	}
	config.ConnConfig.RuntimeParams["search_path"] = schema
	pool, err := pgxpool.NewWithConfig(ctx, config)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { pool.Close(); _, _ = admin.Exec(ctx, "DROP SCHEMA "+schema+" CASCADE"); admin.Close() })
	_, err = pool.Exec(ctx, `CREATE TABLE users(id uuid PRIMARY KEY,created_at timestamptz NOT NULL,email text NOT NULL DEFAULT 'user@research.local');
	 CREATE TABLE auth_sessions(user_id uuid NOT NULL REFERENCES users(id),created_at timestamptz NOT NULL,user_agent text);
	 CREATE TABLE library_folders(id uuid PRIMARY KEY,user_id uuid NOT NULL,parent_id uuid,system_key text,created_at timestamptz NOT NULL);
	 CREATE TABLE user_library_items(user_id uuid,paper_id uuid,folder_id uuid);`)
	if err != nil {
		t.Fatal(err)
	}
	_, file, _, _ := runtime.Caller(0)
	for _, name := range []string{"011_observability.sql", "012_test_accounts.sql", "014_guest_analytics.sql", "015_product_registration_dates.sql"} {
		migration, err := os.ReadFile(filepath.Join(filepath.Dir(file), "../../../../migrations/", name))
		if err != nil {
			t.Fatal(err)
		}
		if _, err = pool.Exec(ctx, string(migration)); err != nil {
			t.Fatal("migration:", err)
		}
	}
	return pool
}
func sampleValue(t *testing.T, samples []Sample, name string, labels ...string) float64 {
	t.Helper()
	for _, s := range samples {
		if s.Name == name && strings.Join(s.Labels, "|") == strings.Join(labels, "|") {
			return s.Value
		}
	}
	t.Fatalf("missing metric %s %v", name, labels)
	return 0
}
func TestMatureCohortsDifferentDayReturnsAndDedupe(t *testing.T) {
	pool := testDB(t)
	ctx := context.Background()
	now := time.Date(2026, 12, 1, 20, 0, 0, 0, time.UTC)
	start := now.AddDate(0, 0, -100)
	if _, err := pool.Exec(ctx, `UPDATE analytics_settings SET started_at=$1`, start); err != nil {
		t.Fatal(err)
	}
	u1, u2, u3 := uuid.New(), uuid.New(), uuid.New()
	base := time.Date(2026, 11, 23, 12, 0, 0, 0, time.UTC)
	for i, u := range []uuid.UUID{u1, u2, u3} {
		created := base
		if i == 2 {
			created = now.AddDate(0, 0, -2)
		}
		if _, err := pool.Exec(ctx, `INSERT INTO users(id,created_at)VALUES($1,$2)`, u, created); err != nil {
			t.Fatal(err)
		}
	}
	p1, p2 := uuid.New(), uuid.New()
	for i, p := range []uuid.UUID{p1, p2} {
		u := []uuid.UUID{u1, u2}[i]
		if _, err := pool.Exec(ctx, `INSERT INTO library_folders(id,user_id,created_at) VALUES($1,$2,$3);`, p, u, base); err != nil {
			t.Fatal(err)
		}
		RegisterProject(ctx, pool, u, p, nil, base)
	}
	returnAt := base.Add(7*24*time.Hour - time.Hour)
	action := uuid.New()
	e := Event{ActionID: action, Type: "action_started", Feature: "summary", At: base, ProjectID: &p1}
	if err := insert(ctx, pool, u1, e, "server"); err != nil {
		t.Fatal(err)
	}
	e.Type = "action_finished"
	e.Outcome = "failed"
	e.At = returnAt
	if err := insert(ctx, pool, u1, e, "server"); err != nil {
		t.Fatal(err)
	}
	e.Outcome = "success"
	if err := insert(ctx, pool, u1, e, "server"); err != nil {
		t.Fatal(err)
	}
	e.Type = "result_viewed"
	e.Outcome = ""
	for i := 0; i < 2; i++ {
		if err := insert(ctx, pool, u1, e, "client"); err != nil {
			t.Fatal(err)
		}
	}
	for i := 0; i < 2; i++ {
		if err := insert(ctx, pool, u2, Event{ActionID: uuid.New(), Type: "project_opened", ProjectID: &p2, At: base.Add(time.Duration(i+1) * time.Hour)}, "client"); err != nil {
			t.Fatal(err)
		}
	}
	samples, err := Aggregate(ctx, pool, now)
	if err != nil {
		t.Fatal(err)
	}
	for _, check := range []struct {
		name   string
		labels []string
		want   float64
	}{
		{"retention_users", []string{"d7", "eligible"}, 2}, {"retention_users", []string{"d7", "returned"}, 1},
		{"project_return_projects", []string{"7d", "eligible"}, 2}, {"project_return_projects", []string{"7d", "returned"}, 1},
		{"feature_uses", []string{"summary"}, 1}, {"feature_users", []string{"summary"}, 1},
		{"activation_users", []string{"eligible"}, 2}, {"activation_users", []string{"activated"}, 1},
	} {
		t.Run(fmt.Sprint(check.name, check.labels), func(t *testing.T) {
			if got := sampleValue(t, samples, check.name, check.labels...); got != check.want {
				t.Fatalf("got %v want %v", got, check.want)
			}
		})
	}
	var n int
	if err := pool.QueryRow(ctx, `SELECT count(*) FROM analytics_events WHERE user_id=$1 AND action_id=$2 AND event_type='action_finished' AND outcome='success'`, u1, action).Scan(&n); err != nil || n != 1 {
		t.Fatalf("logical retries were not deduplicated: n=%d err=%v", n, err)
	}
}
func TestNoMatureCohortHasZeroDenominatorAndNoInventedLatency(t *testing.T) {
	pool := testDB(t)
	samples, err := Aggregate(context.Background(), pool, time.Now().UTC())
	if err != nil {
		t.Fatal(err)
	}
	if sampleValue(t, samples, "retention_users", "d30", "eligible") != 0 ||
		sampleValue(t, samples, "retention_all_users", "d30", "eligible") != 0 {
		t.Fatal("empty cohort is not empty")
	}
	for _, s := range samples {
		if s.Name == "time_to_first_value_seconds" {
			t.Fatal("invented latency without observations")
		}
	}
}

func TestRegistrationWindowsAndObservableReturnDays(t *testing.T) {
	pool := testDB(t)
	ctx := context.Background()
	now := time.Date(2026, 12, 13, 16, 0, 0, 0, time.UTC)
	started := now.AddDate(0, 0, -45)
	if _, err := pool.Exec(ctx, `UPDATE analytics_settings SET started_at = $1`, started); err != nil {
		t.Fatal(err)
	}

	for _, account := range []struct {
		ageDays int
		returns []int
	}{
		{100, nil},         // Both return days predate tracking.
		{52, []int{7, 30}}, // D7 was only partially observed, D30 was complete.
		{51, []int{7}},     // Signed up before tracking, both days fully observable.
		{42, []int{8}},     // Outside the recent D7 cohorts, returned a day late.
		{30, []int{30}},    // Today's D30 is still incomplete.
		{8, []int{7, 7}},   // Two actions on the same day count as one return.
		{7, []int{7}},      // Today's D7 is still incomplete.
		{1, nil},
		{-1, nil}, // Beyond the snapshot.
	} {
		id := uuid.New()
		created := now.AddDate(0, 0, -account.ageDays)
		if _, err := pool.Exec(ctx, `INSERT INTO users(id,created_at) VALUES($1,$2)`, id, created); err != nil {
			t.Fatal(err)
		}
		for _, day := range account.returns {
			event := Event{ActionID: uuid.New(), Type: "paper_opened", At: created.AddDate(0, 0, day)}
			if err := insert(ctx, pool, id, event, "client"); err != nil {
				t.Fatal(err)
			}
		}
	}

	samples, err := Aggregate(ctx, pool, now)
	if err != nil {
		t.Fatal(err)
	}
	for _, check := range []struct {
		metric string
		labels []string
		want   float64
	}{
		{"registered_users", nil, 8},
		{"new_registrations", []string{"1d"}, 1},
		{"new_registrations", []string{"7d"}, 2},
		{"new_registrations", []string{"30d"}, 4},
		{"retention_all_users", []string{"d7", "eligible"}, 4},
		{"retention_all_users", []string{"d7", "returned"}, 2},
		{"retention_all_users", []string{"d30", "eligible"}, 3},
		{"retention_all_users", []string{"d30", "returned"}, 1},
		{"retention_users", []string{"d7", "eligible"}, 2},
		{"retention_users", []string{"d7", "returned"}, 1},
		{"retention_users", []string{"d30", "eligible"}, 1},
		{"retention_users", []string{"d30", "returned"}, 0},
	} {
		if got := sampleValue(t, samples, check.metric, check.labels...); got != check.want {
			t.Errorf("%s %v = %v, want %v", check.metric, check.labels, got, check.want)
		}
	}
}

func TestProvisionedAccountsStartAtFirstBrowserLogin(t *testing.T) {
	pool := testDB(t)
	ctx := context.Background()
	now := time.Date(2026, 12, 13, 16, 0, 0, 0, time.UTC)
	provisioned := now.AddDate(0, 0, -47)
	firstLogin := now.AddDate(0, 0, -9)
	latest := now.Add(-time.Hour)
	used, unused, example := uuid.New(), uuid.New(), uuid.New()

	if _, err := pool.Exec(ctx, `UPDATE analytics_settings SET started_at = $1`, provisioned.Add(-time.Hour)); err != nil {
		t.Fatal(err)
	}
	_, err := pool.Exec(ctx, `INSERT INTO users (id, email, created_at) VALUES
		($1, 'used@Odyssey.Test', $4), ($2, 'unused@odyssey.test', $4),
		($3, 'ignored@example.com', $4), ($5, 'ordinary@research.local', $6)`,
		used, unused, example, provisioned, uuid.New(), latest)
	if err != nil {
		t.Fatal(err)
	}
	_, err = pool.Exec(ctx, `INSERT INTO auth_sessions (user_id, created_at, user_agent) VALUES
		($1, $4, 'Odyssey account provisioning verification'),
		($1, $5, 'Mozilla/5.0 Firefox'), ($1, $6, 'Mozilla/5.0 Firefox'),
		($2, $4, 'curl/8'), ($2, $6, 'Mozilla/5.0 HeadlessChrome'),
		($3, $6, 'Mozilla/5.0 Safari')`, used, unused, example, provisioned, firstLogin, latest)
	if err != nil {
		t.Fatal(err)
	}
	for _, action := range []struct {
		user uuid.UUID
		at   time.Time
	}{
		{used, firstLogin.Add(-time.Hour)},
		{used, firstLogin.Add(time.Hour)},
		{used, firstLogin.AddDate(0, 0, 7)},
		{unused, latest},
		{example, latest},
	} {
		event := Event{ActionID: uuid.New(), Type: "result_viewed", Feature: "translation", At: action.at}
		if err := insert(ctx, pool, action.user, event, "client"); err != nil {
			t.Fatal(err)
		}
	}

	samples, err := Aggregate(ctx, pool, now)
	if err != nil {
		t.Fatal(err)
	}
	for _, check := range []struct {
		metric string
		labels []string
		want   float64
	}{
		{"registered_users", nil, 2},
		{"new_registrations", []string{"1d"}, 1},
		{"new_registrations", []string{"7d"}, 1},
		{"new_registrations", []string{"30d"}, 2},
		{"activation_users", []string{"activated"}, 1},
		{"time_to_first_value_seconds", []string{"0.5"}, 3600},
		{"retention_all_users", []string{"d7", "eligible"}, 1},
		{"retention_all_users", []string{"d7", "returned"}, 1},
		{"retention_all_users", []string{"d30", "eligible"}, 0},
		{"retention_users", []string{"w1", "returned"}, 1},
		{"feature_uses", []string{"translation"}, 2},
		{"active_users", []string{"1d"}, 0},
	} {
		if got := sampleValue(t, samples, check.metric, check.labels...); got != check.want {
			t.Errorf("%s %v = %v, want %v", check.metric, check.labels, got, check.want)
		}
	}
}

func TestClientCannotForgeServerOutcomes(t *testing.T) {
	for _, kind := range []string{"action_started", "action_finished", "unknown"} {
		if ValidateClient(Event{ActionID: uuid.New(), Type: kind}) {
			t.Fatal("accepted server event", kind)
		}
	}
	if ValidateClient(Event{ActionID: uuid.New(), Type: "result_viewed", Feature: "arbitrary"}) {
		t.Fatal("accepted unbounded feature")
	}
}

func TestTestAccountsDoNotAffectProductMetrics(t *testing.T) {
	pool := testDB(t)
	ctx := context.Background()
	now := time.Date(2026, 12, 1, 20, 0, 0, 0, time.UTC)
	created := now.AddDate(0, 0, -31)
	if _, err := pool.Exec(ctx, `UPDATE analytics_settings SET started_at=$1`, now.AddDate(0, 0, -100)); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO users(id,created_at) VALUES($1,$2)`, uuid.New(), created); err != nil {
		t.Fatal(err)
	}
	before, err := Aggregate(ctx, pool, now)
	if err != nil {
		t.Fatal(err)
	}
	user, project := uuid.New(), uuid.New()
	if _, err := pool.Exec(ctx, `INSERT INTO users(id,created_at,is_test) VALUES($1,$2,true)`, user, created); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `INSERT INTO library_folders(id,user_id,created_at) VALUES($1,$2,$3)`, project, user, created); err != nil {
		t.Fatal(err)
	}
	RegisterProject(ctx, pool, user, project, nil, created)
	positive := int16(1)
	for _, kind := range []string{"action_started", "action_finished", "result_viewed", "project_opened", "paper_opened", "paper_saved", "note_created", "result_copied", "feedback"} {
		e := Event{ActionID: uuid.New(), Type: kind, Feature: "summary", ProjectID: &project, At: now.Add(-time.Hour)}
		if kind == "action_finished" {
			e.Outcome = "success"
		}
		if kind == "feedback" {
			e.Feedback = &positive
		}
		if err := insert(ctx, pool, user, e, "server"); err != nil {
			t.Fatal(err)
		}
	}
	for _, feature := range []string{"search", "deep_research"} {
		action := uuid.New()
		if err := insert(ctx, pool, user, Event{ActionID: action, Type: "action_finished", Feature: feature, Outcome: "success", At: now.AddDate(0, 0, -8)}, "server"); err != nil {
			t.Fatal(err)
		}
		for _, kind := range []string{"paper_opened", "paper_saved"} {
			if err := insert(ctx, pool, user, Event{ActionID: uuid.New(), Type: kind, SourceActionID: &action, ProjectID: &project, At: now.AddDate(0, 0, -7)}, "client"); err != nil {
				t.Fatal(err)
			}
		}
	}
	after, err := Aggregate(ctx, pool, now)
	if err != nil {
		t.Fatal(err)
	}
	if len(before) != len(after) {
		t.Fatalf("test users added product metric series: before=%d after=%d", len(before), len(after))
	}
	for _, s := range before {
		if got := sampleValue(t, after, s.Name, s.Labels...); got != s.Value {
			t.Errorf("test user changed %s %v: got %v want %v", s.Name, s.Labels, got, s.Value)
		}
	}
	if got := sampleValue(t, after, "registered_users"); got != 1 {
		t.Fatalf("registered users includes test account: %v", got)
	}
	var raw int
	if err := pool.QueryRow(ctx, `SELECT count(*) FROM analytics_events WHERE user_id=$1`, user).Scan(&raw); err != nil || raw == 0 {
		t.Fatalf("test events must remain available for diagnostics: rows=%d err=%v", raw, err)
	}
}
