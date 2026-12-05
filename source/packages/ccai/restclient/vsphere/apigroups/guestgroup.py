"""
    .. module:: guestgroup
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Guest OS operations API group for :class:`VSphereClient`.
        Adds the VMware-Tools-ready and IP-address waiters, plus the
        guest-customization apply method.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


import ipaddress
import os
import time
import uuid

from http import HTTPStatus

from typing import Callable, List, Optional

from ccai.errors.exceptions import SemanticError
from ccai.errors.raising import raise_for_http_status

from ccai.restclient.vsphere.apigroups.basegroup import BaseGroup
from ccai.restclient.vsphere.apigroups.customizationrenderers import (
    CLOUD_CONFIG_TYPE_CLOUDINIT,
    LinuxCloudInitRenderer,
    WindowsSysprepRenderer,
    build_adapter_mappings,
    build_adapter_settings,
    build_global_dns_settings,
    build_linux_configuration,
    render_cloudinit_metadata,
)
from ccai.restclient.vsphere.apigroups.waiters import (
    VSphereWaitInvalidStateError,
    VSphereWaitTimeoutError,
)
from ccai.restclient.vsphere.aspectsvsphere import (
    AspectsVSphere,
    DEFAULT_VSPHERE_ASPECTS,
)
from ccai.restclient.vsphere.enums.powerstate import PowerState
from ccai.restclient.vsphere.specs.vmguestcustomization import (
    VmGuestCustomizationSpec,
)
from ccai.restclient.vsphere.vspheretaskhandle import (
    VSphereTaskHandle,
    handle_for_synchronous_response,
)
from ccai.restclient.vsphere.reauthenticatingsession import ReauthenticatingSession


IP_FAMILY_IPV4 = "ipv4"
IP_FAMILY_IPV6 = "ipv6"

TOOLS_STATE_RUNNING = "RUNNING"


class GuestGroup(BaseGroup):
    """
        Guest OS operations.

        Hosts the in-guest waiter methods (tools-ready, ip-address) and
        the customization-apply entry point.  The poll loops are
        Aspects-driven and accept injected ``state_fetcher`` / ``clock``
        / ``sleeper`` callables so tests can drive deterministic state
        sequences without real time.
    """

    BASE_LEAF = "/api/vcenter/vm"

    GUEST_IDENTITY_LEAF = "/guest/identity"
    GUEST_NETWORKING_LEAF = "/guest/networking/interfaces"
    GUEST_LOCAL_FILESYSTEM_LEAF = "/guest/local-filesystem"
    GUEST_CUSTOMIZATION_LEAF = "/guest/customization"
    HARDWARE_ETHERNET_LEAF = "/hardware/ethernet"

    # Name of the global DNS settings field of the CustomizationSpec.  The
    # published API reference spells it "global_DNS_settings" up to vSphere
    # 8.0 U3 and "global_dns_settings" from 9.0 on; set this attribute on
    # the group (client.Guest) for a vCenter that takes the other spelling.
    GLOBAL_DNS_SETTINGS_FIELD = "global_DNS_settings"

    # ------------------------------------------------------------------
    # Tools-ready waiter
    # ------------------------------------------------------------------

    def get_tools_state(
        self,
        *,
        vm: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> str:
        """
            Read the VMware Tools state for a VM.

            :param vm: VM identifier.
            :param aspects: Behaviour controls.

            :returns: A tools-state string (e.g. ``"RUNNING"``,
                ``"NOT_RUNNING"``, ``"STARTING"``).
        """
        client = self.client
        leaf = "{}/{}/tools".format(self.BASE_LEAF, self.encode_segment(value=vm))
        url = client.build_url(leaf=leaf)
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.get(url, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(resp.status_code, resp.content, url, context="GuestGroup.get_tools_state")
        body = resp.json()
        if isinstance(body, dict):
            raw_state = body.get("run_state")
            if raw_state is None:
                raw_state = body.get("state")
        else:
            raw_state = body
        rtnval = "" if raw_state is None else str(raw_state)
        return rtnval

    def wait_for_tools_ready(
        self,
        *,
        vm: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
        state_fetcher: Optional[Callable[[str], str]] = None,
        sleeper: Optional[Callable[[float], None]] = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> str:
        """
            Poll the VMware Tools state until it reports ``RUNNING``.

            :param vm: VM identifier.
            :param aspects: Behaviour controls.
            :param state_fetcher: Optional injected callable that
                returns the current tools-state string for a vm-id.
            :param sleeper: Optional override for ``time.sleep``.
            :param clock: Optional override for ``time.monotonic``.

            :returns: The final tools-state string (always ``RUNNING``).

            :raises: VSphereWaitTimeoutError
        """
        interval = aspects.completion_interval
        timeout = aspects.completion_timeout

        if clock is None:
            clock = time.monotonic
        if sleeper is None:
            sleeper = time.sleep

        if state_fetcher is None:
            def _fetch(vmid: str) -> str:
                inner_rtnval = self.get_tools_state(vm=vmid, aspects=aspects)
                return inner_rtnval
            state_fetcher = _fetch

        started = clock()
        last_observed: Optional[str] = None
        rtnval: Optional[str] = None

        while True:
            elapsed = clock() - started
            if elapsed > timeout:
                err_msg_lines = [
                    "GuestGroup.wait_for_tools_ready timed out.",
                    "VM: {}".format(vm),
                    "TIMEOUT: {}s".format(timeout),
                    "ELAPSED: {}s".format(elapsed),
                    "LAST OBSERVED: {!r}".format(last_observed),
                ]
                err_msg = os.linesep.join(err_msg_lines)
                raise VSphereWaitTimeoutError(err_msg, observed=last_observed)

            observed = state_fetcher(vm)
            last_observed = observed

            if observed == TOOLS_STATE_RUNNING:
                rtnval = observed
                break

            sleeper(interval)

        return rtnval

    # ------------------------------------------------------------------
    # IP-address waiter
    # ------------------------------------------------------------------

    def get_guest_networking(
        self,
        *,
        vm: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> List[dict]:
        """
            Retrieve the guest NIC inventory reported via tools.

            :param vm: VM identifier.
            :param aspects: Behaviour controls.

            :returns: List of NIC dicts as reported by vCenter.
        """
        client = self.client
        leaf = "{}/{}{}".format(self.BASE_LEAF, self.encode_segment(value=vm), self.GUEST_NETWORKING_LEAF)
        url = client.build_url(leaf=leaf)
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.get(url, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(
                resp.status_code, resp.content, url, context="GuestGroup.get_guest_networking",
            )
        body = resp.json()
        if isinstance(body, list):
            rtnval = body
        else:
            rtnval = []
        return rtnval

    def wait_for_ip_address(
        self,
        *,
        vm: str,
        nic_index: int = 0,
        family: str = IP_FAMILY_IPV4,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
        networking_fetcher: Optional[Callable[[str], List[dict]]] = None,
        power_state_fetcher: Optional[Callable[[str], PowerState]] = None,
        sleeper: Optional[Callable[[float], None]] = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> str:
        """
            Poll the guest's NIC inventory until a non-empty address is
            reported for ``nic_index`` in the requested ``family``.

            If the VM is observed to transition to ``POWERED_OFF`` mid-
            wait, :class:`VSphereWaitInvalidStateError` is raised — the
            address will never arrive.

            :param vm: VM identifier.
            :param nic_index: Zero-based NIC ordinal.
            :param family: ``"ipv4"`` or ``"ipv6"``.
            :param aspects: Behaviour controls.
            :param networking_fetcher: Optional injected callable that
                returns the current NIC list for a vm-id.
            :param power_state_fetcher: Optional injected callable
                returning the current :class:`PowerState`; used by tests
                to script a mid-wait power-off scenario.
            :param sleeper: Optional override for ``time.sleep``.
            :param clock: Optional override for ``time.monotonic``.

            :returns: The IP address string.

            :raises: VSphereWaitTimeoutError, VSphereWaitInvalidStateError,
                SemanticError
        """
        if family != IP_FAMILY_IPV4 and family != IP_FAMILY_IPV6:
            err_msg_lines = [
                "GuestGroup.wait_for_ip_address: 'family' must be 'ipv4' or 'ipv6'.",
                "GOT: {!r}".format(family),
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise SemanticError(err_msg)

        interval = aspects.completion_interval
        timeout = aspects.completion_timeout

        if clock is None:
            clock = time.monotonic
        if sleeper is None:
            sleeper = time.sleep

        if networking_fetcher is None:
            def _fetch_nics(vmid: str) -> List[dict]:
                inner_rtnval = self.get_guest_networking(vm=vmid, aspects=aspects)
                return inner_rtnval
            networking_fetcher = _fetch_nics

        started = clock()
        last_observed: Optional[List[dict]] = None
        rtnval: Optional[str] = None

        while True:
            elapsed = clock() - started
            if elapsed > timeout:
                err_msg_lines = [
                    "GuestGroup.wait_for_ip_address timed out.",
                    "VM: {}".format(vm),
                    "NIC INDEX: {}".format(nic_index),
                    "FAMILY: {}".format(family),
                    "TIMEOUT: {}s".format(timeout),
                    "ELAPSED: {}s".format(elapsed),
                ]
                err_msg = os.linesep.join(err_msg_lines)
                raise VSphereWaitTimeoutError(err_msg, observed=last_observed)

            if power_state_fetcher is not None:
                ps = power_state_fetcher(vm)
                if ps == PowerState.POWERED_OFF:
                    err_msg_lines = [
                        "GuestGroup.wait_for_ip_address observed VM powered off.",
                        "VM: {}".format(vm),
                        "OBSERVED: {}".format(ps.value),
                    ]
                    err_msg = os.linesep.join(err_msg_lines)
                    raise VSphereWaitInvalidStateError(err_msg, observed=ps)

            nics = networking_fetcher(vm)
            last_observed = nics

            address = _extract_ip(
                nics=nics, nic_index=nic_index, family=family,
            )
            if address is not None and len(address) > 0:
                rtnval = address
                break

            sleeper(interval)

        return rtnval

    # ------------------------------------------------------------------
    # Guest customization
    # ------------------------------------------------------------------

    def apply_guest_customization_spec(
        self,
        *,
        vm: str,
        spec: VmGuestCustomizationSpec,
        guest_os_family: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VSphereTaskHandle:
        """
            Render a :class:`VmGuestCustomizationSpec` and set it on a VM
            with ``PUT /api/vcenter/vm/{vm}/guest/customization``.

            vCenter only stores the specification: the customization runs
            inside the guest the next time the VM is powered on, and the
            VM has to be powered off when this is called (vCenter answers
            400 otherwise).

            The ``guest_os_family`` controls renderer dispatch.  The
            value is intentionally passed by the caller (rather than
            sniffed inside the call) so the apply step is decoupled
            from the inventory-detection step and remains testable
            without a live VM.

            The spec is sent as a vCenter CustomizationSpec
            (``configuration_spec``, global DNS settings, ``interfaces``):

            - Linux without ``network_configs``: ``cloud_config`` carrying
              the cloud-init user-data of :class:`LinuxCloudInitRenderer`
              (hostname, DNS, SSH keys, first-boot commands) and a
              generated metadata document.  ``interfaces`` is empty:
              vCenter ignores per-adapter settings for cloud-init data.
            - Linux with ``network_configs``: ``linux_config`` (fixed
              hostname, domain taken from the first ``dns_search`` entry),
              the entries mapped onto ``interfaces`` and DNS onto the
              global DNS settings.  SSH keys and first-boot commands have
              no route here and raise.
            - Windows: ``windows_config.sysprep_xml`` carrying the answer
              file of :class:`WindowsSysprepRenderer`, ``network_configs``
              mapped onto ``interfaces`` and the DNS servers set on every
              adapter as well as globally.

            Where ``interfaces`` is used it has one entry per network
            adapter of the VM (read with one extra GET), in PCI slot
            order; an adapter without a ``network_configs`` entry gets
            DHCP.

            :param vm: VM identifier.
            :param spec: Customization spec.
            :param guest_os_family: ``"linux"`` or ``"windows"``.
            :param aspects: Behaviour controls.

            :returns: A completed :class:`VSphereTaskHandle`: the PUT
                answers 204 with no task, so there is nothing to poll and
                ``wait`` returns at once.  ``SUCCEEDED`` means vCenter
                accepted the specification, not that the guest has been
                customized.

            :raises: SemanticError
        """
        family = guest_os_family.lower()
        if family != "linux" and family != "windows":
            err_msg_lines = [
                "Unsupported guest_os_family for customization.",
                "GOT: {!r}".format(guest_os_family),
                "EXPECTED: 'linux' or 'windows'",
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise SemanticError(err_msg)

        hostname = getattr(spec, "hostname", None)
        network_configs = getattr(spec, "network_configs", None)
        has_network_configs = network_configs is not None and len(network_configs) > 0

        # Everything up to the first request only reads the spec, so an
        # invalid spec raises before any HTTP.
        uses_interfaces = True
        windows_dns_servers = None
        if family == "linux" and not has_network_configs:
            uses_interfaces = False
            userdata = LinuxCloudInitRenderer().render(spec=spec)
            instance_id = "{}-{}".format(hostname, uuid.uuid4().hex)
            metadata = render_cloudinit_metadata(hostname=hostname, instance_id=instance_id)
            configuration_spec = {
                "cloud_config": {
                    "type": CLOUD_CONFIG_TYPE_CLOUDINIT,
                    "cloudinit": {"metadata": metadata, "userdata": userdata},
                },
            }
        elif family == "linux":
            configuration_spec = {"linux_config": build_linux_configuration(spec=spec)}
        else:
            # The answer file carries the hostname and the first-logon
            # commands; network and DNS travel in the CustomizationSpec,
            # so the renderer is not given them.
            unattend_spec = VmGuestCustomizationSpec(
                hostname=hostname,
                ssh_authorized_keys=getattr(spec, "ssh_authorized_keys", None),
                run_command_scripts=getattr(spec, "run_command_scripts", None),
            )
            sysprep_xml = WindowsSysprepRenderer().render(spec=unattend_spec)
            configuration_spec = {"windows_config": {"sysprep_xml": sysprep_xml}}
            windows_dns_servers = getattr(spec, "dns_servers", None)

        adapter_settings = build_adapter_settings(network_configs=network_configs)
        global_dns_settings = build_global_dns_settings(spec=spec)

        interfaces: List[dict] = []
        if uses_interfaces:
            adapter_count = self._count_network_adapters(vm=vm, aspects=aspects)
            interfaces = build_adapter_mappings(
                adapter_settings=adapter_settings, adapter_count=adapter_count,
                windows_dns_servers=windows_dns_servers,
            )

        client = self.client
        leaf = "{}/{}{}".format(self.BASE_LEAF, self.encode_segment(value=vm), self.GUEST_CUSTOMIZATION_LEAF)
        url = client.build_url(leaf=leaf)
        body = {
            "spec": {
                "configuration_spec": configuration_spec,
                self.GLOBAL_DNS_SETTINGS_FIELD: global_dns_settings,
                "interfaces": interfaces,
            },
        }
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.put(url, json=body, timeout=aspects.completion_timeout)
        if resp.status_code not in (HTTPStatus.OK, HTTPStatus.NO_CONTENT):
            raise_for_http_status(
                resp.status_code, resp.content, url,
                context="GuestGroup.apply_guest_customization_spec",
            )
        rtnval = handle_for_synchronous_response(client=client, resp=resp)
        return rtnval

    def _count_network_adapters(
        self,
        *,
        vm: str,
        aspects: AspectsVSphere,
    ) -> int:
        """
            Count the virtual Ethernet adapters of a VM
            (``GET /api/vcenter/vm/{vm}/hardware/ethernet``).

            :param vm: VM identifier.
            :param aspects: Behaviour controls.

            :returns: The number of adapters.
        """
        client = self.client
        leaf = "{}/{}{}".format(self.BASE_LEAF, self.encode_segment(value=vm), self.HARDWARE_ETHERNET_LEAF)
        url = client.build_url(leaf=leaf)
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.get(url, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(
                resp.status_code, resp.content, url,
                context="GuestGroup.apply_guest_customization_spec",
            )
        body = resp.json()
        rtnval = 0
        if isinstance(body, list):
            rtnval = len(body)
        return rtnval


def _extract_ip(
    *,
    nics: List[dict],
    nic_index: int,
    family: str,
) -> Optional[str]:
    """
        Pull an address of the requested family for the NIC ordinal
        out of a vCenter networking payload.

        :param nics: The NIC list as returned by vCenter.
        :param nic_index: Zero-based NIC ordinal.
        :param family: ``"ipv4"`` or ``"ipv6"``.

        :returns: The address string or ``None`` if not yet present.
    """
    if nics is None:
        return None
    if len(nics) <= nic_index:
        return None

    entry = nics[nic_index]
    if not isinstance(entry, dict):
        return None

    ip_block = entry.get("ip")
    if not isinstance(ip_block, dict):
        ip_block = entry

    candidates = ip_block.get("ip_addresses")
    if candidates is None:
        candidates = []

    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        address = candidate.get("ip_address")
        if address is None:
            address = candidate.get("address")
        if address is None or len(str(address)) == 0:
            continue

        # The documented IpAddressInfo ({ip_address, prefix_length, origin,
        # state}) carries no family field, so the family is derived from
        # the address; an explicit family key is still honoured.
        ip_family = candidate.get("ip_address_family")
        if ip_family is None:
            ip_family = candidate.get("family")

        parsed = None
        try:
            parsed = ipaddress.ip_address(str(address).split("%", 1)[0])
        except ValueError:
            parsed = None

        if ip_family is not None:
            normalized = str(ip_family).lower()
        elif parsed is not None:
            normalized = "ipv{}".format(parsed.version)
        else:
            continue

        if "ipv4" in normalized and family == IP_FAMILY_IPV4:
            rtnval = str(address)
            return rtnval
        if "ipv6" in normalized and family == IP_FAMILY_IPV6:
            rtnval = str(address)
            return rtnval

    return None
