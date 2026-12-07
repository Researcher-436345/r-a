package main

import (
	"context"
	"log"
	"net/http"
	"time"

	"github.com/centraluniversity/researcher/internal/app"
	"github.com/centraluniversity/researcher/internal/modules/analytics"
	"github.com/centraluniversity/researcher/internal/modules/feed"
	"github.com/centraluniversity/researcher/internal/platform/config"
	"github.com/centraluniversity/researcher/internal/platform/db"
	"github.com/centraluniversity/researcher/internal/platform/observability"
	"github.com/centraluniversity/researcher/internal/platform/queue"
	"github.com/centraluniversity/researcher/internal/platform/storage"
	"github.com/redis/go-redis/v9"
)

func main() {
	observability.Start("api")
	cfg := config.Load()
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	pool, err := db.Connect(ctx, cfg.DatabaseURL)
	if err != nil {
		log.Fatal(err)
	}
	defer pool.Close()
	analytics.Bind(pool)
	analytics.StartAggregator(pool)
	analytics.StartGuestAggregator(pool)
	s3, err := storage.New(cfg.S3Endpoint, cfg.S3PublicEndpoint, cfg.S3AccessKey, cfg.S3SecretKey, cfg.S3Bucket, cfg.S3Region, cfg.S3PresignExpire)
	if err != nil {
		log.Fatal(err)
	}
	if err := s3.EnsureBucket(ctx); err != nil {
		log.Printf("ensure bucket: %v", err)
	}
	q, err := queue.NewClient(cfg.RedisURL)
	if err != nil {
		log.Fatal(err)
	}
	defer q.Close()
	redisOpts, err := redis.ParseURL(cfg.RedisURL)
	if err != nil {
		log.Fatal(err)
	}
	redisClient := redis.NewClient(redisOpts)
	defer redisClient.Close()
	go feed.NewService(cfg, pool, redisClient).WarmDescriptions(context.Background())
	handler := app.Router(app.Deps{
		Config:  cfg,
		DB:      pool,
		Storage: s3,
		Queue:   q,
		Redis:   redisClient,
	})
	log.Printf("%s listening on %s", cfg.AppName, cfg.HTTPAddr)
	log.Fatal(http.ListenAndServe(cfg.HTTPAddr, observability.HTTP("api", handler)))
}
