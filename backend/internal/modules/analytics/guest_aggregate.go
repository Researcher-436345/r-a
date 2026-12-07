package analytics

import (
	"context"
	"fmt"
	"log"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promauto"
)

var guestAggregationErrors = promauto.NewCounter(prometheus.CounterOpts{Name: "ra_guest_aggregation_errors_total", Help: "Failed guest aggregation cycles; the last good snapshot stays available."})

var guestSpecs = map[string][]string{
	"tracking_started_timestamp_seconds": {}, "aggregation_last_success_timestamp_seconds": {},
	"known_browsers": {}, "active_browsers": {"window"}, "value_browsers": {"window"},
	"sessions": {"window"}, "page_views": {"window", "source"}, "paper_opens": {"window"},
	"feature_browsers": {"feature"}, "feature_uses": {"feature"},
	"action_results": {"feature", "outcome"}, "retention_browsers": {"period", "state"},
}

// Guest snapshots are independent of registered-user metrics and refresh once a minute.
func StartGuestAggregator(pool *pgxpool.Pool) {
	c := newAggregateCollector("ra_guest_", guestSpecs)
	prometheus.MustRegister(c)
	go func() {
		for {
			ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
			samples, err := AggregateGuests(ctx, pool, time.Now().UTC())
			cancel()
			if err != nil {
				guestAggregationErrors.Inc()
				log.Printf("guest aggregation: %v", err)
			} else {
				c.mu.Lock()
				c.samples = samples
				c.mu.Unlock()
			}
			time.Sleep(time.Minute)
		}
	}()
}

func AggregateGuests(ctx context.Context, pool *pgxpool.Pool, now time.Time) ([]Sample, error) {

	tx, err := pool.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly})
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	if _, err = tx.Exec(ctx, `SET LOCAL TIME ZONE 'UTC'`); err != nil {
		return nil, err
	}

	var samples []Sample
	add := func(name string, value float64, labels ...string) {
		samples = append(samples, Sample{Name: name, Value: value, Labels: labels})
	}
	var started time.Time
	var known float64
	err = tx.QueryRow(ctx, `SELECT guests_started_at,(SELECT count(*)::float8 FROM analytics_product_guests WHERE created_at<=$1)
	 FROM analytics_settings WHERE singleton`, now).Scan(&started, &known)
	if err != nil {
		return nil, err
	}
	add("tracking_started_timestamp_seconds", float64(started.Unix()))
	add("known_browsers", known)

	for _, window := range []struct {
		name string
		days int
	}{{"1d", 1}, {"7d", 7}, {"30d", 30}} {
		var active, value, sessions, papers float64
		err = tx.QueryRow(ctx, `SELECT
		 count(DISTINCT guest_id) FILTER(WHERE event_type IN ('page_viewed','paper_opened','action_started','result_viewed','result_copied'))::float8,
		 count(DISTINCT guest_id) FILTER(WHERE event_type='result_viewed')::float8,
		 count(DISTINCT (guest_id,session_id)) FILTER(WHERE session_id IS NOT NULL)::float8,
		 count(*) FILTER(WHERE event_type='paper_opened')::float8
		 FROM analytics_product_guest_events WHERE occurred_at>=$1::timestamptz-make_interval(days=>$2) AND occurred_at<=$1`, now, window.days).Scan(&active, &value, &sessions, &papers)
		if err != nil {
			return nil, fmt.Errorf("guest activity: %w", err)
		}
		add("active_browsers", active, window.name)
		add("value_browsers", value, window.name)
		add("sessions", sessions, window.name)
		add("paper_opens", papers, window.name)

		rows, err := tx.Query(ctx, `WITH sources(source) AS(VALUES('feed'),('search'),('library'),('reader'),('other'))
		 SELECT s.source,count(e.id)::float8 FROM sources s LEFT JOIN analytics_product_guest_events e ON e.source=s.source
		 AND e.event_type='page_viewed' AND e.occurred_at>=$1::timestamptz-make_interval(days=>$2) AND e.occurred_at<=$1 GROUP BY s.source`, now, window.days)
		if err != nil {
			return nil, err
		}
		for rows.Next() {
			var source string
			var count float64
			if err = rows.Scan(&source, &count); err != nil {
				rows.Close()
				return nil, err
			}
			add("page_views", count, window.name, source)
		}
		err = rows.Err()
		rows.Close()
		if err != nil {
			return nil, err
		}
	}

	rows, err := tx.Query(ctx, `WITH features(feature) AS(VALUES('summary'),('translation'),('chat'),('explanation'),('search'),('deep_research'))
	 SELECT f.feature,count(DISTINCT e.guest_id)::float8,count(e.id)::float8 FROM features f
	 LEFT JOIN analytics_product_guest_events e ON e.feature=f.feature AND e.event_type='result_viewed'
	 AND e.occurred_at>=$1::timestamptz-interval '30 days' AND e.occurred_at<=$1 GROUP BY f.feature`, now)
	if err != nil {
		return nil, err
	}
	for rows.Next() {
		var feature string
		var browsers, uses float64
		if err = rows.Scan(&feature, &browsers, &uses); err != nil {
			rows.Close()
			return nil, err
		}
		add("feature_browsers", browsers, feature)
		add("feature_uses", uses, feature)
	}
	err = rows.Err()
	rows.Close()
	if err != nil {
		return nil, err
	}

	rows, err = tx.Query(ctx, `SELECT feature,outcome,count(*)::float8 FROM analytics_product_guest_events
	 WHERE producer='server' AND event_type='action_finished' AND occurred_at>=$1::timestamptz-interval '30 days' AND occurred_at<=$1 GROUP BY feature,outcome`, now)
	if err != nil {
		return nil, err
	}
	for rows.Next() {
		var feature, outcome string
		var count float64
		if err = rows.Scan(&feature, &outcome, &count); err != nil {
			rows.Close()
			return nil, err
		}
		add("action_results", count, feature, outcome)
	}
	err = rows.Err()
	rows.Close()
	if err != nil {
		return nil, err
	}

	rows, err = tx.Query(ctx, `WITH periods(name,day) AS(VALUES('d7',7),('d30',30)), cohorts AS(
	 SELECT p.*,g.id,g.created_at::date AS cohort_date FROM periods p JOIN analytics_product_guests g ON g.created_at >= $2
	 AND g.created_at::date BETWEEN ($1::timestamptz::date-p.day-30) AND ($1::timestamptz::date-p.day-1)
	) SELECT p.name,count(c.id)::float8,count(c.id) FILTER(WHERE EXISTS(
	 SELECT 1 FROM analytics_product_guest_events e WHERE e.guest_id=c.id AND e.event_type IN ('page_viewed','paper_opened','action_started','result_viewed','result_copied')
	 AND e.occurred_at::date=c.cohort_date+c.day
	))::float8 FROM periods p LEFT JOIN cohorts c ON c.name=p.name GROUP BY p.name`, now, started)
	if err != nil {
		return nil, err
	}
	for rows.Next() {
		var period string
		var eligible, returned float64
		if err = rows.Scan(&period, &eligible, &returned); err != nil {
			rows.Close()
			return nil, err
		}
		add("retention_browsers", eligible, period, "eligible")
		add("retention_browsers", returned, period, "returned")
	}
	err = rows.Err()
	rows.Close()
	if err != nil {
		return nil, err
	}

	if err = tx.Commit(ctx); err != nil {
		return nil, err
	}
	add("aggregation_last_success_timestamp_seconds", float64(now.Unix()))

	return samples, nil
}
