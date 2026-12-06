"""
    Behavioural tests for the TaggingGroup tag surface added for the
    provisioning per-run ownership tag (MYT-427): ``ensure_tag``,
    ``find_tag``, ``delete_tag`` and the ``ensure_category``
    ``associable_types`` / concurrent-create handling.  A recording fake of
    the vCenter tagging endpoints stands in for the transport; no real
    vCenter is contacted.
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2026, Code Craft AI LLC"
__credits__ = []


import json

from http import HTTPStatus
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import MagicMock
from urllib.parse import unquote

from ccai import testbase

from ccai.credentials.basiccredential import BasicCredential
from ccai.errors.exceptions import (
    HttpBadRequestError,
    HttpNotFoundError,
    SkipError,
)

from ccai.restclient.vsphere.apigroups.inventoryerrors import (
    VSphereResourceNotFoundError,
)
from ccai.restclient.vsphere.aspectsvsphere import AspectsVSphere
from ccai.restclient.vsphere.vsphereclient import VSphereClient


_BASE = "https://vc.example.com/api/cis/tagging"

_API_ALREADY_EXISTS = {
    "error_type": "ALREADY_EXISTS",
    "messages": [{"id": "com.vmware.cis.tagging.alreadyExists",
                  "default_message": "Already exists", "args": []}],
}
_REST_ALREADY_EXISTS = {
    "type": "com.vmware.vapi.std.errors.already_exists",
    "value": {"messages": []},
}
_API_INVALID_ARGUMENT = {"error_type": "INVALID_ARGUMENT", "messages": []}


def _resp(*, status: int, payload: Any = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    if payload is None:
        resp.content = b""
        resp.json.side_effect = ValueError("no body")
    else:
        resp.content = json.dumps(payload).encode()
        resp.json.return_value = payload
    return resp


class FakeTaggingService:
    """
        An in-memory stand-in for the vCenter ``/api/cis/tagging`` category
        and tag endpoints.  Every request is recorded as
        ``(method, url, kwargs)`` so tests can assert on what would go on
        the wire.
    """

    def __init__(self) -> None:
        self.requests: List[Tuple[str, str, Dict[str, Any]]] = []
        self.categories: Dict[str, Dict[str, Any]] = {}
        self.tags: Dict[str, Dict[str, Any]] = {}
        # When set, the next create of that kind first lets a "concurrent
        # caller" create the object, then answers with this response.
        self.race_tag_create: Optional[Tuple[int, Any, bool]] = None
        self.race_category_create: Optional[Tuple[int, Any, bool]] = None
        self.delete_status: int = HTTPStatus.NO_CONTENT
        self._next = 0
        return

    def add_category(self, *, name: str) -> str:
        self._next += 1
        category_id = "urn:vmomi:InventoryServiceCategory:c{}:GLOBAL".format(self._next)
        self.categories[category_id] = {"id": category_id, "name": name}
        return category_id

    def add_tag(self, *, category_id: str, name: str) -> str:
        self._next += 1
        tag_id = "urn:vmomi:InventoryServiceTag:t{}:GLOBAL".format(self._next)
        self.tags[tag_id] = {"id": tag_id, "name": name, "category_id": category_id}
        return tag_id

    def install(self, *, session: MagicMock) -> None:
        session.get.side_effect = lambda url, **kw: self._handle("GET", url, kw)
        session.post.side_effect = lambda url, **kw: self._handle("POST", url, kw)
        session.delete.side_effect = lambda url, **kw: self._handle("DELETE", url, kw)
        return

    def calls(self, *, method: str, url: str) -> List[Dict[str, Any]]:
        rtnval = [kw for (m, u, kw) in self.requests if m == method and u == url]
        return rtnval

    def _handle(self, method: str, url: str, kwargs: Dict[str, Any]) -> MagicMock:
        self.requests.append((method, url, kwargs))
        leaf = url[len(_BASE):]
        body = kwargs.get("json")

        if method == "GET" and leaf == "/category":
            rtnval = _resp(status=HTTPStatus.OK, payload=list(self.categories))
        elif method == "GET" and leaf.startswith("/category/"):
            rtnval = self._detail(store=self.categories, key=leaf[len("/category/"):])
        elif method == "POST" and leaf == "/category":
            rtnval = self._create_category(body=body)
        elif method == "POST" and leaf == "/tag?action=list-tags-for-category":
            ids = [t for t, rec in self.tags.items()
                   if rec["category_id"] == body["category_id"]]
            rtnval = _resp(status=HTTPStatus.OK, payload=ids)
        elif method == "GET" and leaf.startswith("/tag/"):
            rtnval = self._detail(store=self.tags, key=leaf[len("/tag/"):])
        elif method == "POST" and leaf == "/tag":
            rtnval = self._create_tag(body=body)
        elif method == "DELETE" and leaf.startswith("/tag/"):
            rtnval = _resp(status=self.delete_status)
        else:
            rtnval = _resp(status=HTTPStatus.NOT_FOUND, payload={"error_type": "NOT_FOUND"})
        return rtnval

    def _detail(self, *, store: Dict[str, Dict[str, Any]], key: str) -> MagicMock:
        record = store.get(unquote(key))
        if record is None:
            rtnval = _resp(status=HTTPStatus.NOT_FOUND, payload={"error_type": "NOT_FOUND"})
        else:
            rtnval = _resp(status=HTTPStatus.OK, payload=dict(record))
        return rtnval

    def _create_category(self, *, body: Dict[str, Any]) -> MagicMock:
        if self.race_category_create is not None:
            status, payload, concurrent = self.race_category_create
            self.race_category_create = None
            if concurrent:
                self.add_category(name=body["name"])
            rtnval = _resp(status=status, payload=payload)
            return rtnval
        rtnval = _resp(status=HTTPStatus.CREATED,
                       payload=self.add_category(name=body["name"]))
        return rtnval

    def _create_tag(self, *, body: Dict[str, Any]) -> MagicMock:
        if self.race_tag_create is not None:
            status, payload, concurrent = self.race_tag_create
            self.race_tag_create = None
            if concurrent:
                self.add_tag(category_id=body["category_id"], name=body["name"])
            rtnval = _resp(status=status, payload=payload)
            return rtnval
        rtnval = _resp(status=HTTPStatus.CREATED,
                       payload=self.add_tag(category_id=body["category_id"],
                                            name=body["name"]))
        return rtnval


def _client_and_fake() -> Tuple[VSphereClient, FakeTaggingService]:
    cred = BasicCredential(
        identifier="vc", categories=["basic"], username="u", password="p"
    )
    client = VSphereClient(host="vc.example.com", credential=cred)
    session = MagicMock()
    client._session = session
    client._auth_token = "token-1"
    fake = FakeTaggingService()
    fake.install(session=session)
    return client, fake


# ----------------------------------------------------------------------
# ensure_tag
# ----------------------------------------------------------------------


def test_ensure_tag_creates_when_absent() -> None:
    client, fake = _client_and_fake()
    category_id = fake.add_category(name="codecraftai-run-id")
    tag_id = client.Tagging.ensure_tag(
        category_id_or_name="codecraftai-run-id", name="run-01",
    )
    creates = fake.calls(method="POST", url=_BASE + "/tag")
    testbase.assert_equal(len(creates), 1)
    testbase.assert_equal(creates[0]["json"], {
        "category_id": category_id, "name": "run-01", "description": "",
    })
    created = [t for t, r in fake.tags.items() if r["name"] == "run-01"]
    testbase.assert_equal([tag_id], created)
    return


def test_ensure_tag_sends_description_on_create() -> None:
    client, fake = _client_and_fake()
    fake.add_category(name="owner")
    client.Tagging.ensure_tag(
        category_id_or_name="owner", name="run-01", description="run 01 VMs",
    )
    creates = fake.calls(method="POST", url=_BASE + "/tag")
    testbase.assert_equal(creates[0]["json"]["description"], "run 01 VMs")
    return


def test_ensure_tag_returns_existing_without_create() -> None:
    client, fake = _client_and_fake()
    category_id = fake.add_category(name="owner")
    fake.add_tag(category_id=category_id, name="other")
    existing = fake.add_tag(category_id=category_id, name="run-01")
    tag_id = client.Tagging.ensure_tag(category_id_or_name="owner", name="run-01")
    testbase.assert_equal(tag_id, existing)
    testbase.assert_equal(len(fake.calls(method="POST", url=_BASE + "/tag")), 0)
    return


def test_ensure_tag_is_idempotent_across_calls() -> None:
    client, fake = _client_and_fake()
    fake.add_category(name="owner")
    first = client.Tagging.ensure_tag(category_id_or_name="owner", name="run-01")
    second = client.Tagging.ensure_tag(category_id_or_name="owner", name="run-01")
    testbase.assert_equal(first, second)
    testbase.assert_equal(len(fake.calls(method="POST", url=_BASE + "/tag")), 1)
    return


def test_ensure_tag_ignores_same_name_in_another_category() -> None:
    client, fake = _client_and_fake()
    owner = fake.add_category(name="owner")
    other = fake.add_category(name="other")
    fake.add_tag(category_id=other, name="run-01")
    tag_id = client.Tagging.ensure_tag(category_id_or_name="owner", name="run-01")
    testbase.assert_equal(fake.tags[tag_id]["category_id"], owner)
    testbase.assert_equal(len(fake.calls(method="POST", url=_BASE + "/tag")), 1)
    return


def test_ensure_tag_accepts_category_id() -> None:
    client, fake = _client_and_fake()
    category_id = fake.add_category(name="owner")
    client.Tagging.ensure_tag(category_id_or_name=category_id, name="run-01")
    creates = fake.calls(method="POST", url=_BASE + "/tag")
    testbase.assert_equal(creates[0]["json"]["category_id"], category_id)
    # An id match needs no category detail reads.
    detail_reads = [u for (m, u, _) in fake.requests
                    if m == "GET" and u.startswith(_BASE + "/category/")]
    testbase.assert_equal(detail_reads, [])
    return


def test_ensure_tag_lists_tags_with_category_in_body() -> None:
    client, fake = _client_and_fake()
    category_id = fake.add_category(name="owner")
    client.Tagging.ensure_tag(category_id_or_name="owner", name="run-01")
    lists = fake.calls(method="POST",
                       url=_BASE + "/tag?action=list-tags-for-category")
    testbase.assert_true(len(lists) >= 1)
    testbase.assert_equal(lists[0]["json"], {"category_id": category_id})
    return


def test_ensure_tag_missing_category_raises_not_found() -> None:
    client, fake = _client_and_fake()
    with testbase.raises(VSphereResourceNotFoundError) as caught:
        client.Tagging.ensure_tag(category_id_or_name="absent", name="run-01")
    testbase.assert_true("absent" in str(caught.exception))
    testbase.assert_equal(len(fake.calls(method="POST", url=_BASE + "/tag")), 0)
    testbase.assert_equal(len(fake.calls(method="POST", url=_BASE + "/category")), 0)
    return


def test_ensure_tag_race_already_exists_returns_existing_id() -> None:
    client, fake = _client_and_fake()
    fake.add_category(name="owner")
    fake.race_tag_create = (HTTPStatus.BAD_REQUEST, _API_ALREADY_EXISTS, True)
    tag_id = client.Tagging.ensure_tag(category_id_or_name="owner", name="run-01")
    testbase.assert_equal(fake.tags[tag_id]["name"], "run-01")
    testbase.assert_equal(len(fake.tags), 1)
    return


def test_ensure_tag_race_rest_envelope_already_exists_returns_existing_id() -> None:
    client, fake = _client_and_fake()
    fake.add_category(name="owner")
    fake.race_tag_create = (HTTPStatus.BAD_REQUEST, _REST_ALREADY_EXISTS, True)
    tag_id = client.Tagging.ensure_tag(category_id_or_name="owner", name="run-01")
    testbase.assert_equal(fake.tags[tag_id]["name"], "run-01")
    return


def test_ensure_tag_other_bad_request_raises() -> None:
    client, fake = _client_and_fake()
    fake.add_category(name="owner")
    fake.race_tag_create = (HTTPStatus.BAD_REQUEST, _API_INVALID_ARGUMENT, False)
    with testbase.raises(HttpBadRequestError):
        client.Tagging.ensure_tag(category_id_or_name="owner", name="run-01")
    return


def test_ensure_tag_bad_request_without_json_body_raises() -> None:
    client, fake = _client_and_fake()
    fake.add_category(name="owner")
    fake.race_tag_create = (HTTPStatus.BAD_REQUEST, None, False)
    with testbase.raises(HttpBadRequestError):
        client.Tagging.ensure_tag(category_id_or_name="owner", name="run-01")
    return


def test_ensure_tag_already_exists_but_not_found_on_reread_raises() -> None:
    client, fake = _client_and_fake()
    fake.add_category(name="owner")
    # ALREADY_EXISTS, but no tag of that exact name is visible afterwards.
    fake.race_tag_create = (HTTPStatus.BAD_REQUEST, _API_ALREADY_EXISTS, False)
    with testbase.raises(HttpBadRequestError) as caught:
        client.Tagging.ensure_tag(category_id_or_name="owner", name="run-01")
    testbase.assert_true("TaggingGroup.ensure_tag" in str(caught.exception))
    return


def test_ensure_tag_passes_aspects_timeout_to_every_request() -> None:
    client, fake = _client_and_fake()
    fake.add_category(name="owner")
    aspects = AspectsVSphere(completion_timeout=7.5)
    client.Tagging.ensure_tag(category_id_or_name="owner", name="run-01",
                              aspects=aspects)
    timeouts = {kw.get("timeout") for (_, _, kw) in fake.requests}
    testbase.assert_equal(timeouts, {7.5})
    return


# ----------------------------------------------------------------------
# find_tag
# ----------------------------------------------------------------------


def test_find_tag_returns_id_when_present() -> None:
    client, fake = _client_and_fake()
    category_id = fake.add_category(name="owner")
    existing = fake.add_tag(category_id=category_id, name="run-01")
    found = client.Tagging.find_tag(category_id_or_name="owner", name="run-01")
    testbase.assert_equal(found, existing)
    return


def test_find_tag_returns_none_when_tag_absent() -> None:
    client, fake = _client_and_fake()
    fake.add_category(name="owner")
    found = client.Tagging.find_tag(category_id_or_name="owner", name="run-01")
    testbase.assert_true(found is None)
    testbase.assert_equal(len(fake.calls(method="POST", url=_BASE + "/tag")), 0)
    return


def test_find_tag_returns_none_when_category_absent() -> None:
    client, fake = _client_and_fake()
    found = client.Tagging.find_tag(category_id_or_name="owner", name="run-01")
    testbase.assert_true(found is None)
    return


# ----------------------------------------------------------------------
# delete_tag
# ----------------------------------------------------------------------


def test_delete_tag_sends_delete_to_tag_path() -> None:
    client, fake = _client_and_fake()
    client.Tagging.delete_tag(tag_id="tag-1")
    deletes = [u for (m, u, _) in fake.requests if m == "DELETE"]
    testbase.assert_equal(deletes, [_BASE + "/tag/tag-1"])
    return


def test_delete_tag_raises_when_missing() -> None:
    client, fake = _client_and_fake()
    fake.delete_status = HTTPStatus.NOT_FOUND
    with testbase.raises(HttpNotFoundError):
        client.Tagging.delete_tag(tag_id="tag-1")
    return


# ----------------------------------------------------------------------
# ensure_category additions
# ----------------------------------------------------------------------


def test_ensure_category_default_associable_types_is_empty() -> None:
    client, fake = _client_and_fake()
    client.Tagging.ensure_category(name="owner")
    creates = fake.calls(method="POST", url=_BASE + "/category")
    testbase.assert_equal(creates[0]["json"]["associable_types"], [])
    testbase.assert_equal(creates[0]["json"]["cardinality"], "MULTIPLE")
    return


def test_ensure_category_sends_associable_types_and_cardinality() -> None:
    client, fake = _client_and_fake()
    client.Tagging.ensure_category(
        name="codecraftai-run-id", cardinality="SINGLE",
        associable_types=["VirtualMachine"],
    )
    creates = fake.calls(method="POST", url=_BASE + "/category")
    testbase.assert_equal(creates[0]["json"], {
        "name": "codecraftai-run-id", "cardinality": "SINGLE",
        "associable_types": ["VirtualMachine"],
    })
    return


def test_ensure_category_race_already_exists_returns_existing_id() -> None:
    client, fake = _client_and_fake()
    fake.race_category_create = (HTTPStatus.BAD_REQUEST, _API_ALREADY_EXISTS, True)
    category_id = client.Tagging.ensure_category(name="owner")
    testbase.assert_equal(fake.categories[category_id]["name"], "owner")
    testbase.assert_equal(len(fake.categories), 1)
    return


def test_ensure_category_other_bad_request_still_raises() -> None:
    client, fake = _client_and_fake()
    fake.race_category_create = (HTTPStatus.BAD_REQUEST, _API_INVALID_ARGUMENT, False)
    with testbase.raises(HttpBadRequestError):
        client.Tagging.ensure_category(name="owner")
    return


# ----------------------------------------------------------------------
# Real vCenter (not run here)
# ----------------------------------------------------------------------


def test_ensure_tag_against_real_vcenter() -> None:
    """
        Creates a category and tag on a real vCenter, races two creates,
        then deletes the tag.  Needs a lab vCenter, so it is skipped here.
    """
    raise SkipError("Needs a real vCenter: the ensure_tag create race and the "
                    "ALREADY_EXISTS body shape are checked against a lab vCenter.")
