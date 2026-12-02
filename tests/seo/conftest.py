# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared fixtures for the SEO tests: an in-memory database and an ISD recap topic."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from spectracut.providers.registry import Service, get_provider
from spectracut.seo.keywords import KeywordCandidate, research

ISD_PROJECT = "isd"
ISD_RECAP = "arma 3 operation recap"
ISD_CHANNEL = "UC-isd"


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


@pytest.fixture
def isd_candidates() -> list[KeywordCandidate]:
    return research(
        ISD_PROJECT,
        ISD_RECAP,
        alterlab=get_provider(Service.alterlab, env={}),
        youtube=get_provider(Service.youtube, env={}),
        channel_id=ISD_CHANNEL,
    )
