"""
    Tests for OvfGroup deploy methods.

    Decision D23 (MYT-658): deploy_from_url, deploy_from_local_ovf and
    parse_descriptor used endpoints that are not part of the vSphere
    Automation REST API, so each raises a deprecation SemanticError and
    sends nothing:
    - deploy_from_url (any scheme)
    - deploy_from_local_ovf (existing file / missing file; the file is not read)
    - parse_descriptor
"""

import os
import tempfile

from unittest.mock import MagicMock

from ccai import testbase

from ccai.credentials.basiccredential import BasicCredential
from ccai.errors.exceptions import SemanticError

from ccai.restclient.vsphere.specs.ovfdeploy import OvfDeploySpec
from ccai.restclient.vsphere.specs.vmplacement import VmPlacementSpec
from ccai.restclient.vsphere.vsphereclient import VSphereClient


def _make_client():
    cred = BasicCredential(
        identifier="vc", categories=["basic"], username="u", password="p",
    )
    client = VSphereClient(host="vc.example.com", credential=cred)
    session = MagicMock()
    client._session = session
    client._auth_token = "tok"
    return client, session


def _assert_deprecated(err_text: str, endpoint: str) -> None:
    testbase.assert_true("deprecated" in err_text)
    testbase.assert_true(endpoint in err_text)
    return


# ----------------------------------------------------------------------
# TestDeployFromUrl
# ----------------------------------------------------------------------


def test_deploy_from_url_is_deprecated() -> None:
    client, session = _make_client()
    target = VmPlacementSpec(cluster="c", folder="f", datastore="ds")
    deploy_spec = OvfDeploySpec(target_vm_name="vm-x")
    with testbase.raises(SemanticError) as cm:
        client.Ovf.deploy_from_url(
            url="https://images.example.com/ubuntu.ova",
            target=target, deploy_spec=deploy_spec,
        )
    _assert_deprecated(str(cm.exception), "/api/vcenter/ovf/deploy-from-url")
    testbase.assert_false(session.post.called)
    return

def test_invalid_scheme() -> None:
    client, _ = _make_client()
    target = VmPlacementSpec(cluster="c")
    deploy_spec = OvfDeploySpec(target_vm_name="vm-x")
    with testbase.raises(SemanticError):
        client.Ovf.deploy_from_url(
            url="ftp://images.example.com/ubuntu.ova",
            target=target, deploy_spec=deploy_spec,
        )
    return


# ----------------------------------------------------------------------
# TestDeployFromLocalOvf
# ----------------------------------------------------------------------


def test_deploy_from_local_ovf_is_deprecated() -> None:
    client, session = _make_client()
    with tempfile.NamedTemporaryFile(suffix=".ovf", delete=False) as tmp:
        tmp.write(b"<?xml version=\"1.0\"?><Envelope/>")
        tmp_path = tmp.name
    try:
        target = VmPlacementSpec(cluster="c")
        deploy_spec = OvfDeploySpec(target_vm_name="v")
        with testbase.raises(SemanticError) as cm:
            client.Ovf.deploy_from_local_ovf(
                ovf_path=tmp_path, target=target, deploy_spec=deploy_spec,
            )
        _assert_deprecated(str(cm.exception), "/api/vcenter/ovf/import")
        testbase.assert_false(session.post.called)
    finally:
        os.remove(tmp_path)
    return

def test_missing_file_raises_deprecation_first() -> None:
    client, _ = _make_client()
    target = VmPlacementSpec(cluster="c")
    deploy_spec = OvfDeploySpec(target_vm_name="v")
    with testbase.raises(SemanticError):
        client.Ovf.deploy_from_local_ovf(
            ovf_path="/nonexistent/path/file.ovf",
            target=target, deploy_spec=deploy_spec,
        )
    return


# ----------------------------------------------------------------------
# TestParseDescriptor
# ----------------------------------------------------------------------


def test_parse_descriptor_is_deprecated() -> None:
    client, session = _make_client()
    with testbase.raises(SemanticError) as cm:
        client.Ovf.parse_descriptor(
            source="https://images.example.com/ubuntu.ovf",
        )
    _assert_deprecated(str(cm.exception), "/api/vcenter/ovf/parse")
    testbase.assert_false(session.post.called)
    return
