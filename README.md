# Atlas 3.3 — pump-prop-2-cloud

Linux / Docker background worker. PAPER only. No authenticated exchange order API. Trading filters and negative-momentum restriction retained. Windows file locks replaced with Linux advisory locks; PowerShell graphics replaced with Pillow PNG; runtime variables replace Windows Vault. Recovery and invalidation events are sent only for actual state changes. WATCH/BEKLE/routine reports remain blocked.

## Deploy
- Extract this archive and upload the files (not the ZIP or its parent folder) to a private GitHub repository root. The Dockerfile must be at the root.
- Northflank combined service: choose the repository and main branch, Dockerfile build, context `/`, Dockerfile `/Dockerfile`, 1 instance, no public port. Use Sandbox limits only (suggest 0.5 vCPU/1 GB if included).
- Attach a persistent volume at `/data` if within your free allowance. Without it, rebuilds can lose the new PAPER journal, caches and history. This package contains no prior database or runtime credentials; it starts a new independent PAPER journal.
- Runtime secrets: `ATLAS_TG_TOKEN` and `ATLAS_TG_CHAT` required. Optional `COINGECKO_DEMO_KEY`, `ATLAS_X_BEARER`, `ATLAS_REDDIT_BEARER` only if you already have valid access. Do not add tokens to GitHub, Docker build arguments or chat. No Gate private keys needed.
- Stop the old local Atlas before starting a cloud instance with the same bot token; otherwise Telegram polling conflicts and duplicate alerts can occur. For an independent test use a different BotFather bot token instead. Start a private chat with that bot.
- Check service logs for `pump-prop-2-cloud | PAPER` and real per-minute counters. Send `/durum` and `/grafik BTC 5m` manually to test Telegram and real candle chart rendering. Routine automatic status remains silent. If deployment fails, stop the cloud service before restarting the Windows Atlas.

## Limits
No public TradingView webhook is configured here. X/Reddit and CoinGecko may require separate credentials. Prop firm rules are unverified. No previous runtime/SQLite history is bundled, and no live network, Telegram or Docker build was tested in the preparation environment. Strategy profitability is not established. This port is tested offline only; monitor actual memory, storage and network use. Do not use it for real orders.
