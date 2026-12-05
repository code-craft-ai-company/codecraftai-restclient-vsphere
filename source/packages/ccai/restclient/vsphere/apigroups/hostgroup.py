"""
    .. module:: hostgroup
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: ESXi host API group for :class:`VSphereClient`.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import List, Optional

from http import HTTPStatus

from ccai.errors.raising import raise_for_http_status

from ccai.restclient.vsphere.apigroups.basegroup import BaseGroup
from ccai.restclient.vsphere.aspectsvsphere import (
    AspectsVSphere,
    DEFAULT_VSPHERE_ASPECTS,
)
from ccai.restclient.vsphere.model.summary import HostSummary
from ccai.restclient.vsphere.reauthenticatingsession import ReauthenticatingSession


class HostGroup(BaseGroup):
    """
        Operations on ESXi hosts (``/api/vcenter/host``).
    """

    BASE_LEAF = "/api/vcenter/host"

    def connect(
        self,
        *,
        host: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> None:
        """
            Connect a host to vCenter.

            :param host: Host identifier.
            :param aspects: Behaviour controls.

            :returns: ``None``
        """
        client = self.client
        url = self.compose_url(parts=[host])
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.post(url, params={"action": "connect"}, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK and resp.status_code != HTTPStatus.NO_CONTENT:
            raise_for_http_status(resp.status_code, resp.content, url, context="HostGroup.connect")
        return None

    def delete(
        self,
        *,
        host: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> None:
        """
            Delete a host from vCenter inventory.

            :param host: Host identifier.
            :param aspects: Behaviour controls.

            :returns: ``None``
        """
        client = self.client
        url = self.compose_url(parts=[host])
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.delete(url, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK and resp.status_code != HTTPStatus.NO_CONTENT:
            raise_for_http_status(resp.status_code, resp.content, url, context="HostGroup.delete")
        return None

    def disconnect(
        self,
        *,
        host: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> None:
        """
            Disconnect a host from vCenter.

            :param host: Host identifier.
            :param aspects: Behaviour controls.

            :returns: ``None``
        """
        client = self.client
        url = self.compose_url(parts=[host])
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.post(url, params={"action": "disconnect"}, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK and resp.status_code != HTTPStatus.NO_CONTENT:
            raise_for_http_status(resp.status_code, resp.content, url, context="HostGroup.disconnect")
        return None

    def list(
        self,
        *,
        clusters: Optional[List[str]] = None,
        connection_states: Optional[List[str]] = None,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> List[HostSummary]:
        """
            List hosts known to vCenter.

            :param clusters: Optional cluster identifiers; only hosts in
                these clusters are listed (``clusters`` filter).
            :param connection_states: Optional connection states, e.g.
                ``["CONNECTED"]`` (``connection_states`` filter).
            :param aspects: Behaviour controls.

            :returns: List of :class:`HostSummary`.
        """
        client = self.client
        url = self.compose_url()
        params = {}
        if clusters is not None:
            params["clusters"] = list(clusters)
        if connection_states is not None:
            params["connection_states"] = list(connection_states)
        sorted_params = self.sort_params(params=params)
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.get(url, params=sorted_params, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(resp.status_code, resp.content, url, context="HostGroup.list")
        body = resp.json()
        rtnval = [HostSummary.from_dict(item) for item in body]
        return rtnval
