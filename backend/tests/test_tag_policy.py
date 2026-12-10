"""Cost tags never carry patient data (GHE-15 H-03, DEV-462)."""
import pytest

from foundation import tag_policy


def test_the_tags_the_deployment_uses_are_clean():
    tags = {"app": "zoiko-access", "cell": "uk-01", "Name": "zoiko-uk-01"}
    assert tag_policy.problems(tags) == []


@pytest.mark.parametrize(("tags", "reason"), [
    ({"patient": "x"}, "patient"),
    ({"cost-centre": "diagnosis-E11"}, "diagnos"),
    ({"owner": "anna@example.com"}, "email address"),
    ({"ref": "943 476 5919"}, "ten-digit"),
    ({"born": "1984-03-02"}, "date"),
    ({"group": "E11.9"}, "diagnosis code"),
    ({"SubjectRef": "abc"}, "Subject"),
])
def test_a_tag_that_may_describe_a_person_is_rejected(tags, reason):
    found = tag_policy.problems(tags)
    assert found and reason in found[0]
    with pytest.raises(ValueError):
        tag_policy.refuse(tags)


def test_terraform_maps_and_lists_are_scanned_with_their_line():
    text = '''
locals {
  tags = { app = "zoiko-access", cell = lower(var.cell_id) }
}
resource "x" "y" {
  labels = {
    app     = "zoiko-access"
    patient = "943 476 5919"
  }
  tags = ["zoiko-clamav", "dx-condition"]
}
'''
    found = tag_policy.scan_terraform(text)
    assert [line for line, _ in found] == [6, 6, 10]
    assert any("ten-digit" in problem for _, problem in found)
    assert any("condition" in problem for _, problem in found)


def test_an_expression_is_checked_as_written():
    assert tag_policy.scan_terraform('tags = { owner = var.patient_name }') != []
    assert tag_policy.scan_terraform('tags = local.tags') == []
