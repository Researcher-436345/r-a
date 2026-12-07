package analytics

import (
	"context"
	"net"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/centraluniversity/researcher/internal/modules/identity"
	"github.com/centraluniversity/researcher/internal/platform/httpx"
	"github.com/centraluniversity/researcher/internal/platform/throttle"
	"github.com/google/uuid"
	"github.com/jackc/pgx/v5/pgxpool"
)

func validateGuestEvent(e Event) bool {
	if e.ProjectID != nil || e.SourceActionID != nil || e.Feedback != nil {
		return false
	}
	switch e.Type {
	case "page_viewed":
		return e.ActionID != uuid.Nil && e.SessionID != nil && *e.SessionID != uuid.Nil && e.Feature == "" && e.PaperID == nil && e.ResultID == nil
	case "paper_opened", "result_viewed", "result_copied":
		return e.SessionID != nil && ValidateClient(e)
	default:
		return false
	}
}

// The gateway appends the actual peer to X-Forwarded-For; client-supplied prefixes are ignored.
func analyticsPeer(r *http.Request) string {
	forwarded := strings.Split(r.Header.Get("X-Forwarded-For"), ",")
	if peer := strings.TrimSpace(forwarded[len(forwarded)-1]); net.ParseIP(peer) != nil {
		return peer
	}
	peer, _, err := net.SplitHostPort(r.RemoteAddr)
	if err != nil {
		return r.RemoteAddr
	}

	return peer
}

func (a API) guestEvents(w http.ResponseWriter, r *http.Request) {

	if identity.UserID(r) != uuid.Nil {
		httpx.Error(w, 400, "Use authenticated analytics for this session")
		return
	}
	if allowed, after := a.Limiter.Hit(r.Context(), throttle.Rule{Name: "analytics:guest:peer", Limit: 600, Window: time.Minute}, analyticsPeer(r)); !allowed {
		w.Header().Set("Retry-After", strconv.Itoa(int(after.Seconds())+1))
		httpx.Error(w, 429, "Analytics rate limit")
		return
	}

	var body struct {
		GuestID uuid.UUID `json:"guest_id"`
		Events  []Event   `json:"events"`
	}
	r.Body = http.MaxBytesReader(w, r.Body, 32<<10)
	if !httpx.DecodeJSON(w, r, &body) {
		return
	}
	if body.GuestID == uuid.Nil || len(body.Events) == 0 || len(body.Events) > 20 {
		httpx.Error(w, 400, "Expected a guest id and 1 to 20 events")
		return
	}
	if allowed, after := a.Limiter.Hit(r.Context(), throttle.Rule{Name: "analytics:guest", Limit: 60, Window: time.Minute}, body.GuestID.String()); !allowed {
		w.Header().Set("Retry-After", strconv.Itoa(int(after.Seconds())+1))
		httpx.Error(w, 429, "Analytics rate limit")
		return
	}

	for _, e := range body.Events {
		if !validateGuestEvent(e) {
			httpx.Error(w, 400, "Invalid guest analytics event")
			return
		}
	}

	ctx, cancel := context.WithTimeout(r.Context(), 3*time.Second)
	defer cancel()
	for _, e := range body.Events {
		if e.ClientAt != nil {
			now := time.Now()
			if e.ClientAt.Before(now.Add(-24*time.Hour)) || e.ClientAt.After(now.Add(2*time.Minute)) {
				continue
			}
			e.At = *e.ClientAt
			if e.At.After(now) {
				e.At = now
			}
		}
		if err := insertGuest(ctx, a.DB, body.GuestID, identity.IsDevelopmentRequest(r), e, "client"); err != nil {
			httpx.Error(w, 503, "Analytics temporarily unavailable")
			return
		}
	}
	w.WriteHeader(http.StatusNoContent)
}

func insertGuest(ctx context.Context, pool *pgxpool.Pool, guest uuid.UUID, isTest bool, e Event, producer string) error {

	if e.At.IsZero() {
		e.At = time.Now()
	}
	_, err := pool.Exec(ctx, `WITH guest AS (
	 INSERT INTO analytics_guests(id,is_test) VALUES($1,$2)
	 ON CONFLICT(id) DO UPDATE SET is_test=analytics_guests.is_test OR EXCLUDED.is_test RETURNING id
	) INSERT INTO analytics_guest_events
	 (guest_id,action_id,session_id,paper_id,result_id,event_type,producer,feature,outcome,cache_hit,locale,device,source,occurred_at)
	 SELECT id,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15 FROM guest
	 ON CONFLICT(guest_id,action_id,event_type) DO UPDATE SET
	 outcome=CASE WHEN analytics_guest_events.outcome='success' THEN 'success' ELSE EXCLUDED.outcome END,
	 cache_hit=analytics_guest_events.cache_hit OR EXCLUDED.cache_hit,
	 occurred_at=CASE WHEN EXCLUDED.event_type='action_finished' AND analytics_guest_events.outcome<>'success' THEN EXCLUDED.occurred_at ELSE analytics_guest_events.occurred_at END,
	 result_id=COALESCE(EXCLUDED.result_id,analytics_guest_events.result_id)`,
		guest, isTest, e.ActionID, e.SessionID, e.PaperID, e.ResultID, e.Type, producer, e.Feature, e.Outcome, e.CacheHit,
		enum(e.Locale, "ru", "en", "unknown"), enum(e.Device, "mobile", "desktop", "unknown"), enum(e.Source, "feed", "search", "library", "reader", "other"), e.At)
	outcome := "saved"
	if err != nil {
		outcome = "failed"
	}
	eventWrites.WithLabelValues(producer, outcome).Inc()

	return err
}
