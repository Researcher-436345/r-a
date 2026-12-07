package identity

import (
	"net"
	"net/http"
	"net/url"
	"strings"

	"github.com/centraluniversity/researcher/internal/platform/observability"
	"github.com/google/uuid"
)

// IsPublicRequest is shared by the gateway, domain services and monolith.
// Public paper handlers still enforce access to public documents only.
func IsPublicRequest(r *http.Request) bool {
	path := r.URL.Path
	if r.Method == http.MethodPost && path == "/analytics/guest/events" {
		return true
	}
	if r.Method == http.MethodGet && (path == "/feed/trending" || path == "/feed/preview") {
		return true
	}
	if r.Method == http.MethodPost && path == "/papers/arxiv/open" {
		return true
	}
	parts := strings.Split(strings.TrimPrefix(path, "/"), "/")
	if len(parts) < 2 || parts[0] != "papers" {
		return false
	}
	if _, err := uuid.Parse(parts[1]); err != nil {
		return false
	}
	if r.Method == http.MethodGet {
		return len(parts) == 2 || (len(parts) == 3 && (parts[2] == "pdf" || parts[2] == "pdf-url"))
	}
	return r.Method == http.MethodPost && len(parts) == 3 && parts[2] == "translate"
}

// GuestOrAuthenticated retains strict authentication on every other endpoint.
func (a API) GuestOrAuthenticated(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if IsPublicRequest(r) && r.Header.Get("Authorization") == "" {
			bindGuest(r)
			next.ServeHTTP(w, r.WithContext(WithUserID(r.Context(), uuid.Nil)))
			return
		}
		a.Middleware(next).ServeHTTP(w, r)
	})
}

func GuestOrAuthenticatedFromGateway(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if IsPublicRequest(r) && r.Header.Get(UserIDHeader) == "" {
			bindGuest(r)
			next.ServeHTTP(w, r.WithContext(WithUserID(r.Context(), uuid.Nil)))
			return
		}
		MiddlewareFromGateway(next).ServeHTTP(w, r)
	})
}

func bindGuest(r *http.Request) {
	id, err := uuid.Parse(r.Header.Get(observability.GuestHeader))
	if err == nil && id != uuid.Nil {
		observability.BindGuest(r.Context(), id.String(), IsDevelopmentRequest(r))
	}
}

// Local frontend checks are retained for diagnosis but excluded from guest product metrics.
func IsDevelopmentRequest(r *http.Request) bool {
	origin, err := url.Parse(r.Header.Get("Origin"))
	if err != nil {
		return false
	}
	host := origin.Hostname()
	ip := net.ParseIP(host)

	return host == "localhost" || (ip != nil && ip.IsLoopback())
}
