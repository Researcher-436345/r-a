package analytics

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/alicebob/miniredis/v2"
	"github.com/centraluniversity/researcher/internal/modules/identity"
	"github.com/centraluniversity/researcher/internal/platform/observability"
	"github.com/centraluniversity/researcher/internal/platform/throttle"
	"github.com/go-chi/chi/v5"
	"github.com/google/uuid"
	"github.com/redis/go-redis/v9"
)

func guestBatch(t *testing.T, handler http.Handler, guest uuid.UUID, events []Event, origin string) int {
	t.Helper()
	body, err := json.Marshal(struct {
		GuestID uuid.UUID `json:"guest_id"`
		Events  []Event   `json:"events"`
	}{guest, events})
	if err != nil {
		t.Fatal(err)
	}
	r := httptest.NewRequest("POST", "/analytics/guest/events", bytes.NewReader(body))
	r.Header.Set("Origin", origin)
	w := httptest.NewRecorder()
	handler.ServeHTTP(w, r)

	return w.Code
}

func TestGuestIntakeDedupeAndSeparateAudience(t *testing.T) {

	pool := testDB(t)
	api := API{DB: pool}
	router := chi.NewRouter()
	router.Use(identity.GuestOrAuthenticatedFromGateway)
	api.Mount(router)
	ctx := context.Background()
	guest, session, paper := uuid.New(), uuid.New(), uuid.New()
	events := []Event{
		{ActionID: uuid.New(), SessionID: &session, Type: "page_viewed", Source: "reader"},
		{ActionID: uuid.New(), SessionID: &session, Type: "paper_opened", PaperID: &paper},
		{ActionID: uuid.New(), SessionID: &session, Type: "result_viewed", Feature: "translation", PaperID: &paper},
	}
	for i := 0; i < 2; i++ {
		if status := guestBatch(t, router, guest, events, "https://research.example"); status != 204 {
			t.Fatalf("guest intake status=%d", status)
		}
	}
	if _, err := pool.Exec(ctx, `INSERT INTO users(id,created_at) VALUES($1,now())`, uuid.New()); err != nil {
		t.Fatal(err)
	}
	registered, err := Aggregate(ctx, pool, time.Now().UTC())
	if err != nil {
		t.Fatal(err)
	}
	if sampleValue(t, registered, "registered_users") != 1 || sampleValue(t, registered, "active_users", "1d") != 0 {
		t.Fatal("guest activity leaked into registered metrics")
	}
	snapshot, err := AggregateGuests(ctx, pool, time.Now().UTC())
	if err != nil {
		t.Fatal(err)
	}
	for _, metric := range []struct {
		name   string
		labels []string
	}{{"known_browsers", nil}, {"active_browsers", []string{"1d"}}, {"sessions", []string{"1d"}},
		{"paper_opens", []string{"1d"}}, {"page_views", []string{"1d", "reader"}}, {"feature_uses", []string{"translation"}}} {
		if got := sampleValue(t, snapshot, metric.name, metric.labels...); got != 1 {
			t.Fatalf("%s: %v, want 1", metric.name, got)
		}
	}
	if sampleValue(t, snapshot, "retention_browsers", "d7", "eligible") != 0 {
		t.Fatal("new guests were treated as a mature retention cohort")
	}

	// Local checks stay in the event log but disappear from every guest aggregate.
	if status := guestBatch(t, router, guest, events, "http://localhost:5180"); status != 204 {
		t.Fatalf("development intake status=%d", status)
	}
	if status := guestBatch(t, router, guest, events, "https://research.example"); status != 204 {
		t.Fatal(status)
	}
	snapshot, err = AggregateGuests(ctx, pool, time.Now().UTC())
	if err != nil {
		t.Fatal(err)
	}
	if sampleValue(t, snapshot, "known_browsers") != 0 || sampleValue(t, snapshot, "feature_uses", "translation") != 0 {
		t.Fatal("development guest was counted as a product guest")
	}
	var count int
	if err := pool.QueryRow(ctx, `SELECT count(*) FROM analytics_guest_events`).Scan(&count); err != nil || count != 3 {
		t.Fatalf("deduplicated events=%d, error=%v", count, err)
	}
}

func TestGuestIntakeValidationAndRateLimit(t *testing.T) {

	pool := testDB(t)
	redisServer := miniredis.RunT(t)
	rdb := redis.NewClient(&redis.Options{Addr: redisServer.Addr()})
	defer rdb.Close()
	router := chi.NewRouter()
	router.Use(identity.GuestOrAuthenticatedFromGateway)
	API{DB: pool, Limiter: &throttle.Limiter{Redis: rdb}}.Mount(router)
	guest, session, project := uuid.New(), uuid.New(), uuid.New()
	valid := Event{ActionID: uuid.New(), SessionID: &session, Type: "page_viewed"}
	for _, invalid := range []Event{
		{ActionID: uuid.New(), SessionID: &session, Type: "action_finished", Feature: "translation"},
		{ActionID: uuid.New(), SessionID: &session, Type: "project_opened", ProjectID: &project},
		{ActionID: uuid.New(), SessionID: &session, Type: "paper_opened"},
		{ActionID: uuid.New(), Type: "page_viewed"},
	} {
		if status := guestBatch(t, router, guest, []Event{invalid}, ""); status != 400 {
			t.Fatalf("invalid event %s accepted: %d", invalid.Type, status)
		}
	}
	if status := guestBatch(t, router, uuid.Nil, []Event{valid}, ""); status != 400 {
		t.Fatal("nil guest accepted")
	}
	guest = uuid.New()
	for i := 0; i < 60; i++ {
		if status := guestBatch(t, router, guest, []Event{valid}, ""); status != 204 {
			t.Fatalf("batch %d: %d", i, status)
		}
	}
	if status := guestBatch(t, router, guest, []Event{valid}, ""); status != 429 {
		t.Fatalf("rate limit status=%d", status)
	}
	for _, path := range []string{"/analytics/events", "/library"} {
		w := httptest.NewRecorder()
		router.ServeHTTP(w, httptest.NewRequest("POST", path, nil))
		if w.Code != 401 {
			t.Fatalf("protected path %s status=%d", path, w.Code)
		}
	}
}

func TestGuestServerActionsAndMatureRetention(t *testing.T) {

	pool := testDB(t)
	ctx := context.Background()
	Bind(pool)
	t.Cleanup(func() { observability.SetObserver(nil) })
	guest, session, action := uuid.New(), uuid.New(), uuid.New()
	handler := observability.HTTP("assistant", identity.GuestOrAuthenticatedFromGateway(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		_, _ = w.Write([]byte("data: {\"type\":\"delta\",\"text\":\"перевод\"}\n\ndata: {\"type\":\"done\"}\n\n"))
	})))
	r := httptest.NewRequest("POST", "/papers/0199934a-513d-4800-80b2-99be47a02211/translate", nil)
	r.Header.Set(observability.GuestHeader, guest.String())
	r.Header.Set(observability.SessionHeader, session.String())
	r.Header.Set(observability.ActionHeader, action.String())
	handler.ServeHTTP(httptest.NewRecorder(), r)
	now := time.Now().UTC()
	first := now.AddDate(0, 0, -8)
	if _, err := pool.Exec(ctx, `UPDATE analytics_settings SET guests_started_at=$1`, first.AddDate(0, 0, -40)); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, `UPDATE analytics_guests SET created_at=$1 WHERE id=$2`, first, guest); err != nil {
		t.Fatal(err)
	}
	if err := insertGuest(ctx, pool, guest, false, Event{ActionID: uuid.New(), SessionID: &session, Type: "page_viewed", At: first.AddDate(0, 0, 7)}, "client"); err != nil {
		t.Fatal(err)
	}
	snapshot, err := AggregateGuests(ctx, pool, now)
	if err != nil {
		t.Fatal(err)
	}
	if sampleValue(t, snapshot, "action_results", "translation", "success") != 1 ||
		sampleValue(t, snapshot, "retention_browsers", "d7", "eligible") != 1 ||
		sampleValue(t, snapshot, "retention_browsers", "d7", "returned") != 1 {
		t.Fatal("server result or mature guest retention was lost")
	}
}
