# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/) once the first release is tagged.

## [Unreleased]

### Added
- Monorepo layout: `backend/`, `frontend/`, `ml/`, `infra/` placeholders, each documenting its planned contents (P1-T1).
- `.editorconfig`, `.gitattributes`, `CONTRIBUTING.md` and this changelog (P1-T1).

### Fixed
- `.gitignore` used unanchored `data/` and `models/` patterns that would have hidden `ml/data/README.md` and any source package named `models` (P1-T1).

## 2026-12-01: Phase 0 complete

### Added
- Approved planning documentation: product requirements, system architecture, database design, AI/ML and dataset strategy, API design, UI/UX specification, security design, deployment strategy, development roadmap, risk register and Phase 0 summary.
- README, MIT licence and `.gitignore`.
