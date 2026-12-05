"""
    .. module:: networkgroup
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Network API group for :class:`VSphereClient`.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import List, Optional

from http import HTTPStatus

from ccai.errors.raising import raise_for_http_status

from ccai.restclient.vsphere.apigroups.basegroup import (
    BaseGroup,
    raise_unsupported_operation,
)
from ccai.restclient.vsphere.aspectsvsphere import (
    AspectsVSphere,
    DEFAULT_VSPHERE_ASPECTS,
)
from ccai.restclient.vsphere.model.network import (
    DistributedSwitchSummary,
    NetworkSummary,
)
from ccai.restclient.vsphere.vspheretaskhandle import VSphereTaskHandle
from ccai.restclient.vsphere.reauthenticatingsession import ReauthenticatingSession


_DVS_LEAF = "/api/vcenter/network/dvs"
_PORTGROUP_LEAF = "/api/vcenter/network/dvportgroup"

_DVS_REMEDY = (
    "manage distributed switches and port groups through the vSphere Web "
    "Services (SOAP) API, e.g. Folder.CreateDVS_Task / "
    "DistributedVirtualSwitch.AddDVPortgroup_Task / Destroy_Task via pyVmomi."
)


class NetworkGroup(BaseGroup):
    """
        Operations on vSphere networks (``/api/vcenter/network``).

        Covers plain network enumeration plus the Distributed Virtual
        Switch (DVS) and distributed port group surface.  The DVS and
        port group create / delete operations used endpoints that do not
        exist in the vSphere Automation REST API; they are deprecated and
        raise :class:`SemanticError` (decision D23, MYT-658).
    """

    BASE_LEAF = "/api/vcenter/network"

    def list(
        self,
        *,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> List[NetworkSummary]:
        """
            List networks known to vCenter.

            :param aspects: Behaviour controls.

            :returns: List of :class:`NetworkSummary`.
        """
        client = self.client
        url = self.compose_url()
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.get(url, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(resp.status_code, resp.content, url, context="NetworkGroup.list")
        body = resp.json()
        rtnval = [NetworkSummary.from_dict(item) for item in body]
        return rtnval

    # ------------------------------------------------------------------
    # Distributed Virtual Switch
    # ------------------------------------------------------------------

    def create_distributed_switch(
        self,
        *,
        name: str,
        datacenter: str,
        version: Optional[str] = None,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VSphereTaskHandle:
        """
            Deprecated: ``POST /api/vcenter/network/dvs`` is not
            part of the vSphere Automation REST API, so this method
            always raises (decision D23, MYT-658).

            :param name: Display name of the new switch.
            :param datacenter: Datacenter identifier the switch lives in.
            :param version: Optional DVS version string.
            :param aspects: Behaviour controls.

            :returns: Never returns.

            :raises: SemanticError
        """
        _ = (name, datacenter, version, aspects)
        raise_unsupported_operation(
            operation="NetworkGroup.create_distributed_switch",
            endpoint="POST /api/vcenter/network/dvs",
            remedy=_DVS_REMEDY,
        )
        return None

    def delete_distributed_switch(
        self,
        *,
        switch: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VSphereTaskHandle:
        """
            Deprecated: ``DELETE /api/vcenter/network/dvs/{switch}`` is not
            part of the vSphere Automation REST API, so this method
            always raises (decision D23, MYT-658).

            :param switch: Distributed switch identifier.
            :param aspects: Behaviour controls.

            :returns: Never returns.

            :raises: SemanticError
        """
        _ = (switch, aspects)
        raise_unsupported_operation(
            operation="NetworkGroup.delete_distributed_switch",
            endpoint="DELETE /api/vcenter/network/dvs/{switch}",
            remedy=_DVS_REMEDY,
        )
        return None

    def list_distributed_switches(
        self,
        *,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> List[DistributedSwitchSummary]:
        """
            List Distributed Virtual Switches known to vCenter.

            :param aspects: Behaviour controls.

            :returns: List of :class:`DistributedSwitchSummary`.
        """
        client = self.client
        url = client.build_url(leaf=_DVS_LEAF)
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.get(url, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(resp.status_code, resp.content, url, context="NetworkGroup.list_distributed_switches")
        body = resp.json()
        rtnval = [DistributedSwitchSummary.from_dict(item) for item in body]
        return rtnval

    # ------------------------------------------------------------------
    # Distributed port group
    # ------------------------------------------------------------------

    def create_port_group(
        self,
        *,
        name: str,
        vlan_id: int,
        switch: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VSphereTaskHandle:
        """
            Deprecated: ``POST /api/vcenter/network/dvportgroup`` is not
            part of the vSphere Automation REST API, so this method
            always raises (decision D23, MYT-658).

            :param name: Port group display name.
            :param vlan_id: VLAN id assigned to the port group.
            :param switch: Owning distributed virtual switch identifier.
            :param aspects: Behaviour controls.

            :returns: Never returns.

            :raises: SemanticError
        """
        _ = (name, vlan_id, switch, aspects)
        raise_unsupported_operation(
            operation="NetworkGroup.create_port_group",
            endpoint="POST /api/vcenter/network/dvportgroup",
            remedy=_DVS_REMEDY,
        )
        return None

    def delete_port_group(
        self,
        *,
        network_id: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VSphereTaskHandle:
        """
            Deprecated: ``DELETE /api/vcenter/network/dvportgroup/{network}`` is not
            part of the vSphere Automation REST API, so this method
            always raises (decision D23, MYT-658).

            :param network_id: Port group identifier.
            :param aspects: Behaviour controls.

            :returns: Never returns.

            :raises: SemanticError
        """
        _ = (network_id, aspects)
        raise_unsupported_operation(
            operation="NetworkGroup.delete_port_group",
            endpoint="DELETE /api/vcenter/network/dvportgroup/{network}",
            remedy=_DVS_REMEDY,
        )
        return None

    def list_port_groups(
        self,
        *,
        switch: Optional[str] = None,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> List[NetworkSummary]:
        """
            List distributed port groups, optionally scoped to a switch.

            :param switch: Optional distributed switch identifier filter.
            :param aspects: Behaviour controls.

            :returns: List of :class:`NetworkSummary`.
        """
        client = self.client
        url = client.build_url(leaf=_PORTGROUP_LEAF)
        params = {}
        if switch is not None:
            params["switches"] = [switch]
        sorted_params = self.sort_params(params=params)
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.get(url, params=sorted_params, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(resp.status_code, resp.content, url, context="NetworkGroup.list_port_groups")
        body = resp.json()
        rtnval = [NetworkSummary.from_dict(item) for item in body]
        return rtnval

    def find_port_group_by_name(
        self,
        *,
        name: str,
        switch: Optional[str] = None,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> Optional[NetworkSummary]:
        """
            Resolve the first distributed port group whose name matches.

            :param name: Port group display name.
            :param switch: Optional distributed switch identifier filter.
            :param aspects: Behaviour controls.

            :returns: A matching :class:`NetworkSummary` or ``None``.
        """
        found = None
        records = self.list_port_groups(switch=switch, aspects=aspects)
        for record in records:
            if record.name == name:
                found = record
                break
        rtnval = found
        return rtnval
