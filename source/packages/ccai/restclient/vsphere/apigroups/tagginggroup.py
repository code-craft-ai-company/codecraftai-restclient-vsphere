"""
    .. module:: tagginggroup
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Tagging API group for :class:`VSphereClient`.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import List, Optional

import os

from http import HTTPStatus

from ccai.errors.raising import raise_for_http_status

from ccai.restclient.vsphere.apigroups.basegroup import BaseGroup
from ccai.restclient.vsphere.apigroups.inventoryerrors import (
    VSphereResourceNotFoundError,
)
from ccai.restclient.vsphere.aspectsvsphere import (
    AspectsVSphere,
    DEFAULT_VSPHERE_ASPECTS,
)
from ccai.restclient.vsphere.reauthenticatingsession import ReauthenticatingSession


_CATEGORY_LEAF = "/api/cis/tagging/category"
_TAG_LEAF = "/api/cis/tagging/tag"
_ASSOCIATION_LEAF = "/api/cis/tagging/tag-association"

# vAPI error type a create reports when the object already exists: the
# /api surface returns {"error_type": "ALREADY_EXISTS", ...}; the legacy
# /rest envelope returns {"type": "com.vmware.vapi.std.errors.already_exists"}.
_ALREADY_EXISTS_ERROR_TYPE = "ALREADY_EXISTS"
_ALREADY_EXISTS_REST_TYPE = "com.vmware.vapi.std.errors.already_exists"


def _unwrap(*, payload):
    """
        Unwrap a vCenter tagging response that may nest its data under a
        ``value`` key (the ``/rest`` legacy envelope) or return it bare
        (the ``/api`` surface).

        :param payload: The decoded JSON body.

        :returns: The unwrapped value.
    """
    if isinstance(payload, dict) and "value" in payload:
        rtnval = payload["value"]
        return rtnval
    rtnval = payload
    return rtnval


def _is_already_exists(*, resp) -> bool:
    """
        Tell whether a failed create response carries the vAPI
        ``ALREADY_EXISTS`` error type.

        :param resp: The HTTP response of the create call.

        :returns: ``True`` only for a 4xx response whose body names the
            already-exists error type; any other failure is ``False``.
    """
    rtnval = False
    if not 400 <= resp.status_code < 500:
        return rtnval
    try:
        body = resp.json()
    except ValueError:
        # Not a JSON error body, so not a vAPI already-exists error.
        return rtnval
    if isinstance(body, dict):
        if body.get("error_type") == _ALREADY_EXISTS_ERROR_TYPE:
            rtnval = True
        elif body.get("type") == _ALREADY_EXISTS_REST_TYPE:
            rtnval = True
    return rtnval


class TaggingGroup(BaseGroup):
    """
        Tagging operations (``/api/cis/tagging``).

        Covers category and tag discovery / creation / deletion, the
        tag-attach and tag-detach association surface, and the
        reverse-lookup helpers the cloud-provisioning venue needs to
        enforce idempotent tag-driven cleanup.
    """

    BASE_LEAF = "/api/cis/tagging"

    def ensure_category(
        self,
        *,
        name: str,
        description: Optional[str] = None,
        cardinality: str = "MULTIPLE",
        associable_types: Optional[List[str]] = None,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> str:
        """
            Return the id of a category with ``name``, creating it when
            it does not already exist.

            When the create fails because a concurrent caller created the
            category first (vAPI ``ALREADY_EXISTS``), the category is read
            again and its id returned.

            :param name: Category display name.
            :param description: Optional category description used only
                when the category is created.
            :param cardinality: ``SINGLE`` or ``MULTIPLE``; used only
                when the category is created.
            :param associable_types: Object types the category's tags may
                be attached to, e.g. ``["VirtualMachine"]``; used only when
                the category is created.  ``None`` or empty allows all types.
            :param aspects: Behaviour controls.

            :returns: The category identifier.

            :raises: The ``ccai.errors`` HTTP error for the status of a
                failed list, read or create call.
        """
        existing = self._find_category_id_by_name(name=name, aspects=aspects)
        if existing is not None:
            rtnval = existing
            return rtnval

        client = self.client
        url = client.build_url(leaf=_CATEGORY_LEAF)
        spec = {
            "name": name,
            "cardinality": cardinality,
            "associable_types": list(associable_types) if associable_types is not None else [],
        }
        if description is not None:
            spec["description"] = description
        session = ReauthenticatingSession(client=client, aspects=aspects)
        # POST /api/cis/tagging/category takes the CreateSpec fields at the
        # top level (the {"create_spec": ...} envelope is the /rest form).
        resp = session.post(url, json=spec, timeout=aspects.completion_timeout)
        if resp.status_code not in (HTTPStatus.OK, HTTPStatus.CREATED):
            if _is_already_exists(resp=resp):
                raced = self._find_category_id_by_name(name=name, aspects=aspects)
                if raced is not None:
                    rtnval = raced
                    return rtnval
            raise_for_http_status(resp.status_code, resp.content, url, context="TaggingGroup.ensure_category")
        body = _unwrap(payload=resp.json())
        rtnval = body if isinstance(body, str) else str(body)
        return rtnval

    def find_tag(
        self,
        *,
        category_id_or_name: str,
        name: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> Optional[str]:
        """
            Return the id of the tag ``name`` in a category, without
            creating anything.

            :param category_id_or_name: The category identifier, or its
                display name.
            :param name: Tag display name.
            :param aspects: Behaviour controls.

            :returns: The tag identifier, or ``None`` when the category or
                the tag does not exist.

            :raises: The ``ccai.errors`` HTTP error for the status of a
                failed list or read call.
        """
        found = None
        category_id = self._resolve_category_id(
            category_id_or_name=category_id_or_name, aspects=aspects,
        )
        if category_id is not None:
            found = self._find_tag_id_in_category(
                category_id=category_id, name=name, aspects=aspects,
            )
        rtnval = found
        return rtnval

    def ensure_tag(
        self,
        *,
        category_id_or_name: str,
        name: str,
        description: str = "",
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> str:
        """
            Return the id of the tag ``name`` in a category, creating the
            tag (``POST /api/cis/tagging/tag``) when it does not exist.

            Idempotent: an existing tag is returned unchanged (its
            description is not updated).  When the create fails because a
            concurrent caller created the tag first (vAPI
            ``ALREADY_EXISTS``), the tag is read again and its id returned.
            The category is not created here; use :meth:`ensure_category`.

            :param category_id_or_name: The category identifier, or its
                display name.
            :param name: Tag display name (unique within the category).
            :param description: Tag description, used only when the tag is
                created.
            :param aspects: Behaviour controls.

            :returns: The tag identifier.

            :raises: :class:`VSphereResourceNotFoundError` when no category
                has that id or name; the ``ccai.errors`` HTTP error for the
                status of a failed list, read or create call.
        """
        category_id = self._resolve_category_id(
            category_id_or_name=category_id_or_name, aspects=aspects,
        )
        if category_id is None:
            err_msg_lines = ["The tag category does not exist."]
            err_msg_lines.append("CATEGORY: {}".format(category_id_or_name))
            err_msg_lines.append("TAG: {}".format(name))
            err_msg_lines.append("Create it first with TaggingGroup.ensure_category.")
            err_msg = os.linesep.join(err_msg_lines)
            raise VSphereResourceNotFoundError(err_msg)

        existing = self._find_tag_id_in_category(
            category_id=category_id, name=name, aspects=aspects,
        )
        if existing is not None:
            rtnval = existing
            return rtnval

        client = self.client
        url = client.build_url(leaf=_TAG_LEAF)
        spec = {
            "category_id": category_id,
            "name": name,
            "description": description,
        }
        session = ReauthenticatingSession(client=client, aspects=aspects)
        # POST /api/cis/tagging/tag takes the CreateSpec fields at the top
        # level (the {"create_spec": ...} envelope is the /rest form).
        resp = session.post(url, json=spec, timeout=aspects.completion_timeout)
        if resp.status_code not in (HTTPStatus.OK, HTTPStatus.CREATED):
            if _is_already_exists(resp=resp):
                raced = self._find_tag_id_in_category(
                    category_id=category_id, name=name, aspects=aspects,
                )
                if raced is not None:
                    rtnval = raced
                    return rtnval
            raise_for_http_status(resp.status_code, resp.content, url, context="TaggingGroup.ensure_tag")
        body = _unwrap(payload=resp.json())
        rtnval = body if isinstance(body, str) else str(body)
        return rtnval

    def delete_tag(
        self,
        *,
        tag_id: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> None:
        """
            Delete a tag (``DELETE /api/cis/tagging/tag/{tag}``).  vCenter
            removes the tag's associations with it.

            :param tag_id: Tag identifier.
            :param aspects: Behaviour controls.

            :returns: ``None``

            :raises: The ``ccai.errors`` HTTP error for the status of a
                failed call (``HttpNotFoundError`` when the tag is gone).
        """
        client = self.client
        url = client.build_url(
            leaf="{}/{}".format(_TAG_LEAF, self.encode_segment(value=tag_id))
        )
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.delete(url, timeout=aspects.completion_timeout)
        if resp.status_code not in (HTTPStatus.OK, HTTPStatus.NO_CONTENT):
            raise_for_http_status(resp.status_code, resp.content, url, context="TaggingGroup.delete_tag")
        return None

    def attach_tag(
        self,
        *,
        tag_id: str,
        object_type: str,
        object_id: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> None:
        """
            Attach a tag to a managed object.

            :param tag_id: Tag identifier.
            :param object_type: vCenter object type, e.g. ``VirtualMachine``.
            :param object_id: Managed object identifier.
            :param aspects: Behaviour controls.

            :returns: ``None``
        """
        client = self.client
        # POST /api/cis/tagging/tag-association/{tag}?action=attach: the
        # "id:{tag}" segment is the /rest form (MYT-658).
        url = client.build_url(
            leaf="{}/{}?action=attach".format(
                _ASSOCIATION_LEAF, self.encode_segment(value=tag_id),
            )
        )
        payload = {"object_id": {"type": object_type, "id": object_id}}
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.post(url, json=payload, timeout=aspects.completion_timeout)
        if resp.status_code not in (HTTPStatus.OK, HTTPStatus.NO_CONTENT):
            raise_for_http_status(resp.status_code, resp.content, url, context="TaggingGroup.attach_tag")
        return None

    def detach_tag(
        self,
        *,
        tag_id: str,
        object_type: str,
        object_id: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> None:
        """
            Detach a tag from a managed object.

            :param tag_id: Tag identifier.
            :param object_type: vCenter object type, e.g. ``VirtualMachine``.
            :param object_id: Managed object identifier.
            :param aspects: Behaviour controls.

            :returns: ``None``
        """
        client = self.client
        # POST /api/cis/tagging/tag-association/{tag}?action=detach: the
        # "id:{tag}" segment is the /rest form (MYT-658).
        url = client.build_url(
            leaf="{}/{}?action=detach".format(
                _ASSOCIATION_LEAF, self.encode_segment(value=tag_id),
            )
        )
        payload = {"object_id": {"type": object_type, "id": object_id}}
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.post(url, json=payload, timeout=aspects.completion_timeout)
        if resp.status_code not in (HTTPStatus.OK, HTTPStatus.NO_CONTENT):
            raise_for_http_status(resp.status_code, resp.content, url, context="TaggingGroup.detach_tag")
        return None

    def list_attached_objects(
        self,
        *,
        tag_id: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> List[dict]:
        """
            List the managed objects a tag is attached to.

            :param tag_id: Tag identifier.
            :param aspects: Behaviour controls.

            :returns: A list of ``{"type": ..., "id": ...}`` dicts.
        """
        client = self.client
        url = client.build_url(
            leaf="{}/{}?action=list-attached-objects".format(
                _ASSOCIATION_LEAF, self.encode_segment(value=tag_id),
            )
        )
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.post(url, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(resp.status_code, resp.content, url, context="TaggingGroup.list_attached_objects")
        body = _unwrap(payload=resp.json())
        rtnval = list(body) if body is not None else []
        return rtnval

    def list_attached_tags(
        self,
        *,
        object_type: str,
        object_id: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> List[str]:
        """
            List the tag ids attached to a managed object.

            :param object_type: vCenter object type, e.g. ``VirtualMachine``.
            :param object_id: Managed object identifier.
            :param aspects: Behaviour controls.

            :returns: A list of tag identifiers.
        """
        client = self.client
        url = client.build_url(
            leaf="{}?action=list-attached-tags".format(_ASSOCIATION_LEAF)
        )
        payload = {"object_id": {"type": object_type, "id": object_id}}
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.post(url, json=payload, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(resp.status_code, resp.content, url, context="TaggingGroup.list_attached_tags")
        body = _unwrap(payload=resp.json())
        rtnval = list(body) if body is not None else []
        return rtnval

    def _find_category_id_by_name(
        self,
        *,
        name: str,
        aspects: AspectsVSphere,
    ) -> Optional[str]:
        """
            Resolve the id of a category by display name.

            :param name: Category display name.
            :param aspects: Behaviour controls.

            :returns: The category identifier, or ``None`` when no
                category carries ``name``.
        """
        client = self.client
        list_url = client.build_url(leaf=_CATEGORY_LEAF)
        session = ReauthenticatingSession(client=client, aspects=aspects)
        list_resp = session.get(list_url, timeout=aspects.completion_timeout)
        if list_resp.status_code != HTTPStatus.OK:
            raise_for_http_status(list_resp.status_code, list_resp.content, list_url, context="TaggingGroup.ensure_category")
        category_ids = _unwrap(payload=list_resp.json())
        if category_ids is None:
            category_ids = []

        found = self._match_detail_by_name(
            leaf=_CATEGORY_LEAF, ids=category_ids, name=name, session=session,
            context="TaggingGroup.ensure_category", aspects=aspects,
        )
        rtnval = found
        return rtnval

    def _resolve_category_id(
        self,
        *,
        category_id_or_name: str,
        aspects: AspectsVSphere,
    ) -> Optional[str]:
        """
            Resolve a category given either its identifier or its display
            name.  An identifier match wins over a name match.

            :param category_id_or_name: The category identifier or name.
            :param aspects: Behaviour controls.

            :returns: The category identifier, or ``None`` when neither an
                id nor a name matches.
        """
        client = self.client
        list_url = client.build_url(leaf=_CATEGORY_LEAF)
        session = ReauthenticatingSession(client=client, aspects=aspects)
        list_resp = session.get(list_url, timeout=aspects.completion_timeout)
        if list_resp.status_code != HTTPStatus.OK:
            raise_for_http_status(list_resp.status_code, list_resp.content, list_url, context="TaggingGroup.resolve_category")
        category_ids = _unwrap(payload=list_resp.json())
        if category_ids is None:
            category_ids = []

        found = None
        if category_id_or_name in category_ids:
            found = category_id_or_name
        else:
            found = self._match_detail_by_name(
                leaf=_CATEGORY_LEAF, ids=category_ids, name=category_id_or_name,
                session=session, context="TaggingGroup.resolve_category",
                aspects=aspects,
            )
        rtnval = found
        return rtnval

    def _find_tag_id_in_category(
        self,
        *,
        category_id: str,
        name: str,
        aspects: AspectsVSphere,
    ) -> Optional[str]:
        """
            Resolve the id of a tag by display name within one category.

            :param category_id: Category identifier.
            :param name: Tag display name.
            :param aspects: Behaviour controls.

            :returns: The tag identifier, or ``None`` when the category has
                no tag named ``name``.
        """
        client = self.client
        # POST /api/cis/tagging/tag?action=list-tags-for-category with the
        # category id in the body (the "id:{category}" segment is /rest).
        list_url = client.build_url(
            leaf="{}?action=list-tags-for-category".format(_TAG_LEAF)
        )
        session = ReauthenticatingSession(client=client, aspects=aspects)
        list_resp = session.post(
            list_url, json={"category_id": category_id},
            timeout=aspects.completion_timeout,
        )
        if list_resp.status_code != HTTPStatus.OK:
            raise_for_http_status(list_resp.status_code, list_resp.content, list_url, context="TaggingGroup.find_tag")
        tag_ids = _unwrap(payload=list_resp.json())
        if tag_ids is None:
            tag_ids = []

        found = self._match_detail_by_name(
            leaf=_TAG_LEAF, ids=tag_ids, name=name, session=session,
            context="TaggingGroup.find_tag", aspects=aspects,
        )
        rtnval = found
        return rtnval

    def _match_detail_by_name(
        self,
        *,
        leaf: str,
        ids: List[str],
        name: str,
        session: ReauthenticatingSession,
        context: str,
        aspects: AspectsVSphere,
    ) -> Optional[str]:
        """
            Read the detail record of each id under ``leaf`` and return
            the first id whose ``name`` equals ``name``.

            :param leaf: The collection leaf (category or tag).
            :param ids: The identifiers to read.
            :param name: The display name to match exactly.
            :param session: The session to read with.
            :param context: Error context for a failed read.
            :param aspects: Behaviour controls.

            :returns: The matching identifier, or ``None``.
        """
        client = self.client
        found = None
        for item_id in ids:
            detail_url = client.build_url(
                leaf="{}/{}".format(leaf, self.encode_segment(value=item_id))
            )
            detail_resp = session.get(detail_url, timeout=aspects.completion_timeout)
            if detail_resp.status_code != HTTPStatus.OK:
                raise_for_http_status(detail_resp.status_code, detail_resp.content, detail_url, context=context)
            detail = _unwrap(payload=detail_resp.json())
            if isinstance(detail, dict) and detail.get("name") == name:
                found = item_id
                break
        rtnval = found
        return rtnval
