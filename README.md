just run
`docker compose up --build`

`docker compose up -d`
`docker compose exec app python seed_mods.py --out /tmp/seeded_mods.json`
`docker cp "$(docker compose ps -q app):/tmp/seeded_mods.json" .\seeded_mods.json`
