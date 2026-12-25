# ADR-0002: Implementation language and stack

- Status: Accepted
- Date: 2026-12-24

## Context
OI-11 asks for the core's language and stack, weighing contributor reach, iteration speed, and maintenance for a small team. ADR-0004 selects a device helper whose client library is written in Python.

## Decision
The core is written in Python 3.11 or later, using the official MCP Python SDK and uiautomator2.

## Alternatives
- **TypeScript**: also has an official MCP SDK, but the helper's client would have to be rewritten or run as a separate process.
- **Rust**: fast and easy to ship as one binary, but slower to iterate on, with the same helper problem.

## Consequences
- Agents connect through MCP, so agents in any language can be recorded.
- The recording format stays language-neutral (SRS C-5).
- Python start-up time counts against the 1-second CLI target (NFR-PERF-004), so heavy imports must load only when needed.
- The viewer uses the standard library's HTTP server with plain HTML, CSS, and JavaScript, so it needs no build step and no extra dependencies.
