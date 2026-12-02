# Harbor API

Go service for berth reservations. Tests: `go test ./...`. Lint:
`golangci-lint run`.

## Branches and deploys

- Open pull requests against `develop`. CI deploys every merge to `develop` to
  staging and every merge to `main` to production, so `main` takes only
  release merges from `develop`.

## Layout

- `internal/berths/` holds the reservation rules; `internal/api/` the HTTP
  handlers, which call `internal/berths/` and never the database directly.
