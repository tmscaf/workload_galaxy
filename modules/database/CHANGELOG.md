# Changelog

## 0.4.0

- Added Titan, a separate 100-table simulation with ten game systems and 98 relationships.
- Switch between a compact Schema overview and full table cards. Search and blocker tracing bring the relevant tables into view.
- Staggered dense Galaxy and Strata markers to make the larger sample easier to explore.

## 0.3.0

- Table details show how to investigate lock waits, query plans, write latency,
  traffic surges and storage growth, with read-only MySQL 8 examples.
- Follow a blocked table to its root transaction and compare queue depth and p95
  with normal values. Open a specific finding from Triage or the sidebar.
- Schema links can now open a paused scenario with a table selected.

## 0.2.0

- Added Structure, Activity, Contention and Latency overlays to Schema.
- Follow a waiting transaction to its root blocker and inspect the example SQL.
- Replay five simulated gaming scenarios over windows from five minutes to 24 hours.

## 0.1.0

- First preview with synthetic MySQL activity, five example findings and the
  Galaxy, Strata, Schema, Activity and Triage views.
- Supports standalone use and the Workload Galaxy shell.
