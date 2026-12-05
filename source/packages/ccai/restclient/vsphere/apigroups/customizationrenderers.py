"""
    .. module:: customizationrenderers
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Renderers that turn a
        :class:`VmGuestCustomizationSpec` into a guest-OS-specific
        payload — cloud-init for Linux, sysprep unattend.xml for
        Windows — and the builders that map its network and DNS
        fields onto the vCenter guest CustomizationSpec.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


import json
import os
import re

from xml.sax.saxutils import escape as xml_escape

from typing import Any, Dict, Iterable, List, Optional

from ccai.errors.exceptions import SemanticError
from ccai.restclient.vsphere.specs.vmguestcustomization import (
    VmGuestCustomizationSpec,
)


_HOSTNAME_RE = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")

# Constant values of the vCenter guest CustomizationSpec
# (PUT /api/vcenter/vm/{vm}/guest/customization).
CLOUD_CONFIG_TYPE_CLOUDINIT = "CLOUDINIT"
HOSTNAME_GENERATOR_TYPE_FIXED = "FIXED"
IP_CONFIG_TYPE_DHCP = "DHCP"
IP_CONFIG_TYPE_STATIC = "STATIC"


def validate_hostname(*, hostname: str) -> None:
    """
        Validate a hostname against DNS-label rules.

        :param hostname: Candidate hostname.

        :returns: ``None``

        :raises: SemanticError
    """
    if hostname is None or len(hostname) == 0:
        err_msg_lines = [
            "Guest customization hostname is required.",
        ]
        err_msg = os.linesep.join(err_msg_lines)
        raise SemanticError(err_msg)

    if _HOSTNAME_RE.match(hostname) is None:
        err_msg_lines = [
            "Guest customization hostname violates DNS-label rules.",
            "GOT: {!r}".format(hostname),
            "RULE: lowercase letters/digits/hyphen, 1-63 chars,",
            "      must not start or end with a hyphen",
        ]
        err_msg = os.linesep.join(err_msg_lines)
        raise SemanticError(err_msg)

    return None


def validate_network_configs(*, network_configs: Optional[Iterable[Any]]) -> None:
    """
        Validate that each entry is consistent with its mode.

        :param network_configs: Iterable of dict-like network entries
            or :class:`NetworkConfig` instances.

        :returns: ``None``

        :raises: SemanticError
    """
    if network_configs is None:
        return None

    for entry in network_configs:
        nic_index = _entry_attr(entry=entry, name="nic_index")
        mode = _entry_attr(entry=entry, name="mode")
        ipv4_address = _entry_attr(entry=entry, name="ipv4_address")
        ipv4_prefix = _entry_attr(entry=entry, name="ipv4_prefix")
        ipv4_gateway = _entry_attr(entry=entry, name="ipv4_gateway")

        if mode == "STATIC":
            if ipv4_address is None or ipv4_prefix is None or ipv4_gateway is None:
                err_msg_lines = [
                    "NetworkConfig in STATIC mode is missing required address fields.",
                    "NIC INDEX: {}".format(nic_index),
                    "HAVE: address={!r} prefix={!r} gateway={!r}".format(
                        ipv4_address, ipv4_prefix, ipv4_gateway,
                    ),
                ]
                err_msg = os.linesep.join(err_msg_lines)
                raise SemanticError(err_msg)
        elif mode == "DHCP":
            if ipv4_address is not None or ipv4_prefix is not None or ipv4_gateway is not None:
                err_msg_lines = [
                    "NetworkConfig in DHCP mode must not declare address fields.",
                    "NIC INDEX: {}".format(nic_index),
                ]
                err_msg = os.linesep.join(err_msg_lines)
                raise SemanticError(err_msg)
        else:
            err_msg_lines = [
                "NetworkConfig mode is invalid.",
                "NIC INDEX: {}".format(nic_index),
                "GOT: {!r}".format(mode),
                "EXPECTED: DHCP or STATIC",
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise SemanticError(err_msg)

    return None


def _entry_attr(*, entry: Any, name: str) -> Any:
    """
        Read an attribute or key off either a dict or a SchemaObject.

        :param entry: The candidate record.
        :param name: Field name.

        :returns: The value or ``None`` if absent.
    """
    if isinstance(entry, dict):
        rtnval = entry.get(name)
        return rtnval
    rtnval = getattr(entry, name, None)
    return rtnval


def reject_unrendered_fields(*, spec: VmGuestCustomizationSpec, renderer: str,
                             field_names: Iterable[str]) -> None:
    """
        Raise when the spec sets a field the renderer cannot deliver, so a
        requested setting is never silently dropped (MYT-455).  Per-NIC
        addressing and Windows DNS travel in the vCenter CustomizationSpec
        (``interfaces[].adapter`` / the global DNS settings) that
        ``GuestGroup.apply_guest_customization_spec`` builds with
        :func:`build_adapter_settings`, :func:`build_adapter_mappings` and
        :func:`build_global_dns_settings`; a renderer's text cannot carry
        them.

        :param spec: The customization spec.
        :param renderer: Renderer name for error reporting.
        :param field_names: Names of the fields the renderer cannot deliver.

        :returns: ``None``

        :raises: SemanticError
    """
    unsupported = []
    for name in field_names:
        value = _spec_field(spec=spec, name=name)
        if value is not None and len(value) > 0:
            unsupported.append(name)

    if len(unsupported) > 0:
        err_msg_lines = [
            "{} cannot deliver these guest customization fields.".format(renderer),
            "FIELDS: {}".format(", ".join(unsupported)),
            "REASON: they would be validated and then silently dropped; per-NIC",
            "        and DNS settings travel in the vCenter CustomizationSpec built",
            "        by GuestGroup.apply_guest_customization_spec, not in this text.",
        ]
        err_msg = os.linesep.join(err_msg_lines)
        raise SemanticError(err_msg)

    return None


def _spec_field(*, spec: VmGuestCustomizationSpec, name: str) -> Any:
    """
        Read a field from the spec, tolerating absent optional fields.

        :param spec: The customization spec.
        :param name: Field name.

        :returns: The value or ``None``.
    """
    rtnval = getattr(spec, name, None)
    return rtnval


def render_cloudinit_metadata(*, hostname: str, instance_id: str) -> str:
    """
        Render the ``metadata`` of a vCenter CloudinitConfiguration, which
        is required next to the optional ``userdata`` and gives cloud-init
        the instance id and the hostname.  No ``network`` key is written,
        so cloud-init keeps its default (DHCP).

        :param hostname: The guest hostname (``local-hostname``).
        :param instance_id: The cloud-init instance id; cloud-init applies
            a customization only when the id differs from the one it last
            saw, so it has to be new for each customization.

        :returns: The metadata as a JSON string (vCenter accepts JSON or
            YAML).
    """
    metadata = {
        "instance-id": instance_id,
        "local-hostname": hostname,
    }
    rtnval = json.dumps(metadata)
    return rtnval


def build_global_dns_settings(*, spec: VmGuestCustomizationSpec) -> Dict[str, Any]:
    """
        Map the DNS fields of the spec onto the vCenter GlobalDNSSettings
        structure (the DNS settings that are not specific to one adapter).

        :param spec: The customization spec.

        :returns: A dict with ``dns_servers`` and ``dns_suffix_list``,
            each present only when the spec sets it (both are optional;
            the structure itself is required, so it may be empty).
    """
    rtnval: Dict[str, Any] = {}

    dns_servers = _spec_field(spec=spec, name="dns_servers")
    if dns_servers is not None and len(dns_servers) > 0:
        rtnval["dns_servers"] = list(dns_servers)

    dns_search = _spec_field(spec=spec, name="dns_search")
    if dns_search is not None and len(dns_search) > 0:
        rtnval["dns_suffix_list"] = list(dns_search)

    return rtnval


def build_linux_configuration(*, spec: VmGuestCustomizationSpec) -> Dict[str, Any]:
    """
        Map the spec onto the vCenter LinuxConfiguration structure
        (``configuration_spec.linux_config``), the configuration under
        which vCenter applies ``interfaces`` and the global DNS settings
        to a Linux guest.

        LinuxConfiguration requires a ``domain``; the spec has no such
        field, so the first ``dns_search`` entry is used.  It has no route
        for SSH keys or first-boot commands, so a spec that sets them is
        refused rather than sent without them.

        :param spec: The customization spec.

        :returns: ``{"hostname": {"type": "FIXED", "fixed_name": ...},
            "domain": ...}``

        :raises: SemanticError
    """
    hostname = _spec_field(spec=spec, name="hostname")
    validate_hostname(hostname=hostname)

    undeliverable = []
    for name in ("ssh_authorized_keys", "run_command_scripts"):
        value = _spec_field(spec=spec, name=name)
        if value is not None and len(value) > 0:
            undeliverable.append(name)

    if len(undeliverable) > 0:
        err_msg_lines = [
            "A Linux guest customization cannot combine network_configs with these fields.",
            "FIELDS: {}".format(", ".join(undeliverable)),
            "REASON: per-NIC settings are delivered by vCenter's 'linux_config'",
            "        customization, which has no route for SSH keys or first-boot",
            "        commands; those are delivered by the cloud-init customization,",
            "        under which vCenter ignores per-NIC settings.",
        ]
        err_msg = os.linesep.join(err_msg_lines)
        raise SemanticError(err_msg)

    dns_search = _spec_field(spec=spec, name="dns_search")
    if dns_search is None or len(dns_search) == 0:
        err_msg_lines = [
            "A Linux guest customization with network_configs needs a domain.",
            "REASON: vCenter's 'linux_config' requires the guest's domain name;",
            "        the first 'dns_search' entry is used and none was given.",
        ]
        err_msg = os.linesep.join(err_msg_lines)
        raise SemanticError(err_msg)

    rtnval = {
        "hostname": {
            "type": HOSTNAME_GENERATOR_TYPE_FIXED,
            "fixed_name": hostname,
        },
        "domain": dns_search[0],
    }
    return rtnval


def build_adapter_settings(*, network_configs: Optional[Iterable[Any]]) -> Dict[int, Dict[str, Any]]:
    """
        Map each network entry of the spec onto a vCenter IPSettings
        structure (``interfaces[].adapter``), keyed by its ``nic_index``.
        Sends nothing, so every input error is raised before any HTTP.

        ``mode`` selects the IPv4 configuration (``DHCP`` or ``STATIC``
        with address, prefix and gateway).  An ``ipv6_address`` adds a
        static IPv6 configuration and needs ``ipv6_prefix``.

        :param network_configs: Iterable of dict-like network entries or
            :class:`NetworkConfig` instances; may be ``None``.

        :returns: A dict of ``nic_index`` to IPSettings dict.

        :raises: SemanticError
    """
    validate_network_configs(network_configs=network_configs)

    rtnval: Dict[int, Dict[str, Any]] = {}
    if network_configs is None:
        return rtnval

    for entry in network_configs:
        nic_index = _entry_attr(entry=entry, name="nic_index")
        if isinstance(nic_index, bool) or not isinstance(nic_index, int) or nic_index < 0:
            err_msg_lines = [
                "NetworkConfig nic_index must be a zero-based integer.",
                "GOT: {!r}".format(nic_index),
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise SemanticError(err_msg)

        if nic_index in rtnval:
            err_msg_lines = [
                "More than one NetworkConfig names the same NIC.",
                "NIC INDEX: {}".format(nic_index),
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise SemanticError(err_msg)

        mode = _entry_attr(entry=entry, name="mode")
        if mode == IP_CONFIG_TYPE_STATIC:
            ipv4 = {
                "type": IP_CONFIG_TYPE_STATIC,
                "ip_address": _entry_attr(entry=entry, name="ipv4_address"),
                "prefix": _entry_attr(entry=entry, name="ipv4_prefix"),
                "gateways": [_entry_attr(entry=entry, name="ipv4_gateway")],
            }
        else:
            ipv4 = {"type": IP_CONFIG_TYPE_DHCP}

        settings: Dict[str, Any] = {"ipv4": ipv4}

        ipv6_address = _entry_attr(entry=entry, name="ipv6_address")
        ipv6_prefix = _entry_attr(entry=entry, name="ipv6_prefix")
        ipv6_gateway = _entry_attr(entry=entry, name="ipv6_gateway")
        if ipv6_address is not None:
            if ipv6_prefix is None:
                err_msg_lines = [
                    "NetworkConfig with an ipv6_address is missing ipv6_prefix.",
                    "NIC INDEX: {}".format(nic_index),
                ]
                err_msg = os.linesep.join(err_msg_lines)
                raise SemanticError(err_msg)
            ipv6: Dict[str, Any] = {
                "type": IP_CONFIG_TYPE_STATIC,
                "ipv6": [{"ip_address": ipv6_address, "prefix": ipv6_prefix}],
            }
            if ipv6_gateway is not None:
                ipv6["gateways"] = [ipv6_gateway]
            settings["ipv6"] = ipv6
        elif ipv6_prefix is not None or ipv6_gateway is not None:
            err_msg_lines = [
                "NetworkConfig declares IPv6 fields without an ipv6_address.",
                "NIC INDEX: {}".format(nic_index),
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise SemanticError(err_msg)

        rtnval[nic_index] = settings

    return rtnval


def build_adapter_mappings(*, adapter_settings: Dict[int, Dict[str, Any]], adapter_count: int,
                           windows_dns_servers: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """
        Build the ``interfaces`` list of the vCenter CustomizationSpec:
        one AdapterMapping per network adapter of the VM, because the
        list has to match the number of adapters.  No ``mac_address`` is
        set, so vCenter assigns the entries to the adapters in PCI slot
        order (entry 0 to the first adapter); an adapter the spec does
        not name gets DHCP.

        :param adapter_settings: Result of :func:`build_adapter_settings`.
        :param adapter_count: Number of network adapters of the VM.
        :param windows_dns_servers: DNS servers of a Windows guest, where
            they are a per-adapter setting (``adapter.windows.dns_servers``);
            ``None`` for other guests.

        :returns: The list of AdapterMapping dicts.

        :raises: SemanticError when an entry names an adapter the VM
            does not have.
    """
    for nic_index in sorted(adapter_settings.keys()):
        if nic_index >= adapter_count:
            err_msg_lines = [
                "NetworkConfig names a network adapter the VM does not have.",
                "NIC INDEX: {}".format(nic_index),
                "ADAPTERS: {}".format(adapter_count),
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise SemanticError(err_msg)

    rtnval: List[Dict[str, Any]] = []
    for nic_index in range(adapter_count):
        settings = adapter_settings.get(nic_index)
        if settings is None:
            adapter: Dict[str, Any] = {"ipv4": {"type": IP_CONFIG_TYPE_DHCP}}
        else:
            adapter = dict(settings)

        if windows_dns_servers is not None and len(windows_dns_servers) > 0:
            adapter["windows"] = {"dns_servers": list(windows_dns_servers)}

        rtnval.append({"adapter": adapter})

    return rtnval


class LinuxCloudInitRenderer:
    """
        Renders a :class:`VmGuestCustomizationSpec` to a cloud-init
        ``#cloud-config`` YAML payload.
    """

    def render(self, *, spec: VmGuestCustomizationSpec) -> str:
        """
            Render the spec to a cloud-init payload.

            :param spec: The customization spec.

            :returns: A cloud-init YAML string ("\n" line endings: it
                is read on a Linux guest).

            :raises: SemanticError
        """
        hostname = _spec_field(spec=spec, name="hostname")
        validate_hostname(hostname=hostname)
        validate_network_configs(
            network_configs=_spec_field(spec=spec, name="network_configs"),
        )
        reject_unrendered_fields(
            spec=spec, renderer="LinuxCloudInitRenderer",
            field_names=("network_configs",),
        )

        lines: List[str] = ["#cloud-config", "hostname: {}".format(hostname)]

        # JSON-quote each value: a JSON string is a valid YAML scalar, so
        # untrusted values cannot inject or break the YAML.
        dns_servers = _spec_field(spec=spec, name="dns_servers")
        dns_search = _spec_field(spec=spec, name="dns_search")
        has_servers = dns_servers is not None and len(dns_servers) > 0
        has_search = dns_search is not None and len(dns_search) > 0
        if has_servers or has_search:
            lines.append("manage_resolv_conf: true")
            lines.append("resolv_conf:")
            if has_servers:
                lines.append("  nameservers:")
                for server in dns_servers:
                    lines.append("    - {}".format(json.dumps(server)))
            if has_search:
                lines.append("  searchdomains:")
                for domain in dns_search:
                    lines.append("    - {}".format(json.dumps(domain)))

        # Top-level ssh_authorized_keys go to the image's default user.
        ssh_keys = _spec_field(spec=spec, name="ssh_authorized_keys")
        if ssh_keys is not None and len(ssh_keys) > 0:
            lines.append("ssh_authorized_keys:")
            for key in ssh_keys:
                lines.append("  - {}".format(json.dumps(key)))

        commands = _spec_field(spec=spec, name="run_command_scripts")
        if commands is not None and len(commands) > 0:
            lines.append("runcmd:")
            for cmd in commands:
                lines.append("  - {}".format(json.dumps(cmd)))

        rtnval = "\n".join(lines)
        return rtnval


class WindowsSysprepRenderer:
    """
        Renders a :class:`VmGuestCustomizationSpec` to a sysprep
        ``unattend.xml`` payload.
    """

    def render(self, *, spec: VmGuestCustomizationSpec) -> str:
        """
            Render the spec to a sysprep unattend.xml payload.

            :param spec: The customization spec.

            :returns: An XML string.

            :raises: SemanticError
        """
        hostname = _spec_field(spec=spec, name="hostname")
        validate_hostname(hostname=hostname)
        validate_network_configs(
            network_configs=_spec_field(spec=spec, name="network_configs"),
        )
        reject_unrendered_fields(
            spec=spec, renderer="WindowsSysprepRenderer",
            field_names=("network_configs", "dns_servers", "dns_search"),
        )

        ssh_keys = _spec_field(spec=spec, name="ssh_authorized_keys")
        if ssh_keys is not None and len(ssh_keys) > 0:
            err_msg_lines = [
                "ssh_authorized_keys is not supported on Windows guests.",
                "COUNT: {}".format(len(ssh_keys)),
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise SemanticError(err_msg)

        lines: List[str] = []
        lines.append("<?xml version=\"1.0\" encoding=\"utf-8\"?>")
        lines.append("<unattend xmlns=\"urn:schemas-microsoft-com:unattend\">")
        lines.append("  <settings pass=\"specialize\">")
        lines.append("    <component name=\"Microsoft-Windows-Shell-Setup\">")
        lines.append("      <ComputerName>{}</ComputerName>".format(hostname))
        lines.append("    </component>")
        lines.append("  </settings>")

        commands = _spec_field(spec=spec, name="run_command_scripts")
        if commands is not None and len(commands) > 0:
            lines.append("  <settings pass=\"oobeSystem\">")
            lines.append("    <component name=\"Microsoft-Windows-Shell-Setup\">")
            lines.append("      <FirstLogonCommands>")
            for index, cmd in enumerate(commands, start=1):
                lines.append("        <SynchronousCommand>")
                lines.append("          <Order>{}</Order>".format(index))
                lines.append("          <CommandLine>{}</CommandLine>".format(xml_escape(cmd)))
                lines.append("        </SynchronousCommand>")
            lines.append("      </FirstLogonCommands>")
            lines.append("    </component>")
            lines.append("  </settings>")

        lines.append("</unattend>")

        rtnval = os.linesep.join(lines)
        return rtnval
