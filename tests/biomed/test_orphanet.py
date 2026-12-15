"""Unit tests for the Orphanet HPO phenotype source."""

from __future__ import annotations

from pathlib import Path

import pytest

from med_research.diseases.orphanet import (
    load_orphanet_phenotypes,
    parse_orphanet_phenotypes,
)
from med_research.diseases.symptom_harvester import _symptom_source_comments

pytestmark = pytest.mark.unit

XML = """<?xml version="1.0" encoding="UTF-8"?>
<JDBOR>
  <HPODisorderSetStatusList count="1">
    <HPODisorderSetStatus id="1">
      <Disorder id="2">
        <OrphaCode>58</OrphaCode>
        <Name lang="en">Alexander disease</Name>
        <HPODisorderAssociationList count="3">
          <HPODisorderAssociation>
            <HPO><HPOId>HP:0001249</HPOId><HPOTerm>Intellectual disability</HPOTerm></HPO>
            <HPOFrequency><Name lang="en">Occasional (29-5%)</Name></HPOFrequency>
          </HPODisorderAssociation>
          <HPODisorderAssociation>
            <HPO><HPOId>HP:0000256</HPOId><HPOTerm>Macrocephaly</HPOTerm></HPO>
            <HPOFrequency><Name lang="en">Very frequent (99-80%)</Name></HPOFrequency>
          </HPODisorderAssociation>
          <HPODisorderAssociation>
            <HPO><HPOId>HP:0000001</HPOId><HPOTerm>Excluded term</HPOTerm></HPO>
            <HPOFrequency><Name lang="en">Excluded (0%)</Name></HPOFrequency>
          </HPODisorderAssociation>
        </HPODisorderAssociationList>
      </Disorder>
    </HPODisorderSetStatus>
  </HPODisorderSetStatusList>
</JDBOR>
"""


def test_parse_orders_by_frequency_and_drops_excluded(tmp_path: Path):
    path = tmp_path / "en_product4.xml"
    path.write_text(XML, encoding="utf-8")
    disorders = parse_orphanet_phenotypes(path)
    assert set(disorders) == {"58"}
    disorder = disorders["58"]
    assert disorder.name == "Alexander disease"
    assert disorder.phenotype_ids == ("HP:0000256", "HP:0001249")
    assert disorder.phenotypes == ("Macrocephaly", "Intellectual disability")


def test_parse_skips_entries_without_an_orpha_code(tmp_path: Path):
    path = tmp_path / "en_product4.xml"
    path.write_text(
        "<JDBOR><HPODisorderSetStatusList><HPODisorderSetStatus><Disorder>"
        "<Name lang='en'>No code</Name></Disorder></HPODisorderSetStatus>"
        "</HPODisorderSetStatusList></JDBOR>",
        encoding="utf-8",
    )
    assert parse_orphanet_phenotypes(path) == {}


def test_load_is_empty_when_file_absent(tmp_path: Path):
    assert load_orphanet_phenotypes(str(tmp_path / "missing.xml")) == {}


def test_orphanet_source_comments_include_attribution():
    comments = _symptom_source_comments("orphanet", "MONDO:0000001")
    assert any("CC-BY-4.0" in comment for comment in comments)
    assert any("Orphanet" in comment for comment in comments)
