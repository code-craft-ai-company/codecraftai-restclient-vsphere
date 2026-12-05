"""
    Regression tests for the Mythos 2026-12 findings fixed in
    codecraftai-restclient-vsphere.  No network: every HTTP exchange goes
    through a MagicMock session installed on the client, and every
    re-authentication is patched.
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2026, Code Craft AI LLC"
__credits__ = []


import json

from unittest.mock import MagicMock, patch

import yaml

from ccai import testbase

from ccai.credentials.basiccredential import BasicCredential
from ccai.errors.exceptions import (
    ConfigurationError,
    HttpBadRequestError,
    HttpForbiddenError,
    HttpInternalServerError,
    HttpUnAuthorizedError,
    SemanticError,
)

from ccai.restclient.vsphere.apigroups.customizationrenderers import (
    LinuxCloudInitRenderer,
    WindowsSysprepRenderer,
    build_adapter_settings,
)
from ccai.restclient.vsphere.apigroups.eventstream import EventStream
from ccai.restclient.vsphere.apigroups.guestgroup import _extract_ip
from ccai.restclient.vsphere.aspectsvsphere import (
    AspectsVSphere,
    DEFAULT_VSPHERE_ASPECTS,
)
from ccai.restclient.vsphere.enums.vmpoweraction import VmPowerAction
from ccai.restclient.vsphere.linkedmode import build_scoped_client
from ccai.restclient.vsphere.model.linkedvcenter import LinkedVCenterRecord
from ccai.restclient.vsphere.model.summary import HostSummary
from ccai.restclient.vsphere.specs.eventfilter import EventFilter
from ccai.restclient.vsphere.specs.vmclone import VmCloneSpec
from ccai.restclient.vsphere.specs.vmguestcustomization import (
    VmGuestCustomizationSpec,
)
from ccai.restclient.vsphere.specs.vmpoweraction import VmPowerActionSpec
from ccai.restclient.vsphere.specs.vmsnapshot import VmSnapshotSpec
from ccai.restclient.vsphere.vsphereclient import VSphereClient
from ccai.restclient.vsphere.vspheresession import mint_session_token
from ccai.restclient.vsphere.vspheretaskhandle import (
    VSphereTaskFailedError,
    VSphereTaskHandle,
)


def _cred():
    rtnval = BasicCredential(
        identifier="vc", categories=["basic"], username="u", password="p",
    )
    return rtnval


def _make_client(**kwargs):
    client = VSphereClient(host="vc.example.com", credential=_cred(), **kwargs)
    client._session = MagicMock()
    client._auth_token = "tok"
    return client


def _resp(status, body=None, raise_value_error=False):
    resp = MagicMock()
    resp.status_code = status
    resp.content = b"" if body is None else json.dumps(body).encode()
    if raise_value_error:
        resp.json.side_effect = ValueError("no body")
    else:
        resp.json.return_value = body
    return resp


# ----------------------------------------------------------------------
# MYT-102: cloud-init renderer emits valid YAML
# ----------------------------------------------------------------------

def test_myt102_ssh_keys_render_valid_yaml() -> None:
    spec = VmGuestCustomizationSpec(
        hostname="web1", ssh_authorized_keys=["ssh-ed25519 AAAA me"],
    )
    doc = yaml.safe_load(LinuxCloudInitRenderer().render(spec=spec))
    testbase.assert_equal(doc["ssh_authorized_keys"], ["ssh-ed25519 AAAA me"])
    return


def test_myt102_dns_search_only_renders_valid_yaml() -> None:
    spec = VmGuestCustomizationSpec(hostname="web1", dns_search=["example.com"])
    doc = yaml.safe_load(LinuxCloudInitRenderer().render(spec=spec))
    testbase.assert_equal(doc["resolv_conf"]["searchdomains"], ["example.com"])
    testbase.assert_true(doc["manage_resolv_conf"])
    return


def test_myt102_full_spec_renders_valid_yaml_with_lf_endings() -> None:
    spec = VmGuestCustomizationSpec(
        hostname="web1", dns_servers=["8.8.8.8"], dns_search=["example.com"],
        ssh_authorized_keys=["ssh-rsa AAAA"], run_command_scripts=["echo hi"],
    )
    text = LinuxCloudInitRenderer().render(spec=spec)
    testbase.assert_true(text.startswith("#cloud-config\n"))
    testbase.assert_false("\r" in text)
    doc = yaml.safe_load(text)
    testbase.assert_equal(doc["hostname"], "web1")
    testbase.assert_equal(doc["resolv_conf"]["nameservers"], ["8.8.8.8"])
    testbase.assert_equal(doc["runcmd"], ["echo hi"])
    return


# ----------------------------------------------------------------------
# MYT-455: network settings are rejected instead of silently dropped
# ----------------------------------------------------------------------

def test_myt455_static_network_config_is_rejected() -> None:
    spec = VmGuestCustomizationSpec(
        hostname="web1",
        network_configs=[{
            "nic_index": 0, "mode": "STATIC", "ipv4_address": "10.0.0.5",
            "ipv4_prefix": 24, "ipv4_gateway": "10.0.0.1",
        }],
    )
    with testbase.raises(SemanticError):
        LinuxCloudInitRenderer().render(spec=spec)
    return


def test_myt455_windows_dns_is_rejected() -> None:
    spec = VmGuestCustomizationSpec(hostname="web1", dns_servers=["10.0.0.2"])
    with testbase.raises(SemanticError):
        WindowsSysprepRenderer().render(spec=spec)
    return


# ----------------------------------------------------------------------
# MYT-658 / MYT-455 (D36): guest customization on the documented
# PUT /api/vcenter/vm/{vm}/guest/customization {"spec": CustomizationSpec}
# ----------------------------------------------------------------------

_STATIC_NIC_1 = {
    "nic_index": 1, "mode": "STATIC", "ipv4_address": "10.0.0.5",
    "ipv4_prefix": 24, "ipv4_gateway": "10.0.0.1",
}


def _customization_client(nics=None):
    client = _make_client()
    if nics is not None:
        client._session.get.return_value = _resp(200, nics)
    client._session.put.return_value = _resp(204, raise_value_error=True)
    return client


def _sent_customization_spec(client):
    rtnval = client._session.put.call_args.kwargs["json"]["spec"]
    return rtnval


def test_myt658_guest_customization_uses_documented_put() -> None:
    client = _customization_client()
    spec = VmGuestCustomizationSpec(hostname="web1")
    client.Guest.apply_guest_customization_spec(
        vm="vm-1", spec=spec, guest_os_family="linux",
    )
    testbase.assert_false(client._session.post.called)
    testbase.assert_equal(client._session.put.call_count, 1)
    url = client._session.put.call_args.args[0]
    testbase.assert_true(url.endswith("/api/vcenter/vm/vm-1/guest/customization"), url)
    body = client._session.put.call_args.kwargs["json"]
    testbase.assert_equal(sorted(body.keys()), ["spec"])
    testbase.assert_equal(
        sorted(body["spec"].keys()),
        ["configuration_spec", "global_DNS_settings", "interfaces"],
    )
    return


def test_myt658_linux_customization_sends_cloudinit_metadata_and_userdata() -> None:
    client = _customization_client()
    spec = VmGuestCustomizationSpec(
        hostname="web1", ssh_authorized_keys=["ssh-ed25519 AAAA me"],
    )
    client.Guest.apply_guest_customization_spec(
        vm="vm-1", spec=spec, guest_os_family="linux",
    )
    sent = _sent_customization_spec(client)
    testbase.assert_equal(sorted(sent["configuration_spec"].keys()), ["cloud_config"])
    cloud_config = sent["configuration_spec"]["cloud_config"]
    testbase.assert_equal(cloud_config["type"], "CLOUDINIT")
    metadata = json.loads(cloud_config["cloudinit"]["metadata"])
    testbase.assert_equal(metadata["local-hostname"], "web1")
    testbase.assert_true(metadata["instance-id"].startswith("web1-"))
    userdata = yaml.safe_load(cloud_config["cloudinit"]["userdata"])
    testbase.assert_equal(userdata["ssh_authorized_keys"], ["ssh-ed25519 AAAA me"])
    return


def test_myt658_linux_cloudinit_customization_sends_no_interfaces() -> None:
    client = _customization_client()
    spec = VmGuestCustomizationSpec(hostname="web1", dns_servers=["10.0.0.2"])
    client.Guest.apply_guest_customization_spec(
        vm="vm-1", spec=spec, guest_os_family="linux",
    )
    sent = _sent_customization_spec(client)
    testbase.assert_equal(sent["interfaces"], [])
    testbase.assert_equal(sent["global_DNS_settings"], {"dns_servers": ["10.0.0.2"]})
    testbase.assert_false(client._session.get.called)
    return


def test_myt658_customization_instance_id_is_new_for_each_call() -> None:
    client = _customization_client()
    spec = VmGuestCustomizationSpec(hostname="web1")
    instance_ids = []
    for _ in range(2):
        client.Guest.apply_guest_customization_spec(
            vm="vm-1", spec=spec, guest_os_family="linux",
        )
        cloudinit = _sent_customization_spec(client)["configuration_spec"]["cloud_config"]["cloudinit"]
        instance_ids.append(json.loads(cloudinit["metadata"])["instance-id"])
    testbase.assert_true(instance_ids[0] != instance_ids[1], instance_ids[0])
    return


def test_myt658_customization_handle_is_complete_without_polling() -> None:
    client = _customization_client()
    spec = VmGuestCustomizationSpec(hostname="web1")
    handle = client.Guest.apply_guest_customization_spec(
        vm="vm-1", spec=spec, guest_os_family="linux",
    )
    testbase.assert_true(handle.is_done())
    handle.wait(aspects=DEFAULT_VSPHERE_ASPECTS)
    testbase.assert_false(client._session.get.called)
    testbase.assert_equal(handle.resource_id, None)
    return


def test_myt658_customization_dns_field_name_can_be_switched() -> None:
    client = _customization_client()
    client.Guest.GLOBAL_DNS_SETTINGS_FIELD = "global_dns_settings"
    spec = VmGuestCustomizationSpec(hostname="web1", dns_search=["example.com"])
    client.Guest.apply_guest_customization_spec(
        vm="vm-1", spec=spec, guest_os_family="linux",
    )
    sent = _sent_customization_spec(client)
    testbase.assert_equal(
        sent["global_dns_settings"], {"dns_suffix_list": ["example.com"]},
    )
    testbase.assert_false("global_DNS_settings" in sent)
    return


def test_myt658_customization_rejection_is_raised() -> None:
    client = _customization_client()
    # vCenter answers 400 (NotAllowedInCurrentState) for a powered-on VM.
    client._session.put.return_value = _resp(400, {"error_type": "NOT_ALLOWED_IN_CURRENT_STATE"})
    spec = VmGuestCustomizationSpec(hostname="web1")
    with testbase.raises(HttpBadRequestError):
        client.Guest.apply_guest_customization_spec(
            vm="vm-1", spec=spec, guest_os_family="linux",
        )
    return


def test_myt455_linux_static_network_maps_to_interfaces() -> None:
    client = _customization_client(nics=[{"nic": "4000"}, {"nic": "4001"}])
    spec = VmGuestCustomizationSpec(
        hostname="web1", dns_servers=["10.0.0.2"], dns_search=["example.com"],
        network_configs=[_STATIC_NIC_1],
    )
    client.Guest.apply_guest_customization_spec(
        vm="vm-1", spec=spec, guest_os_family="linux",
    )
    nics_url = client._session.get.call_args.args[0]
    testbase.assert_true(nics_url.endswith("/api/vcenter/vm/vm-1/hardware/ethernet"), nics_url)
    sent = _sent_customization_spec(client)
    testbase.assert_equal(sent["configuration_spec"], {
        "linux_config": {
            "hostname": {"type": "FIXED", "fixed_name": "web1"},
            "domain": "example.com",
        },
    })
    testbase.assert_equal(sent["interfaces"], [
        {"adapter": {"ipv4": {"type": "DHCP"}}},
        {"adapter": {"ipv4": {
            "type": "STATIC", "ip_address": "10.0.0.5", "prefix": 24,
            "gateways": ["10.0.0.1"],
        }}},
    ])
    testbase.assert_equal(sent["global_DNS_settings"], {
        "dns_servers": ["10.0.0.2"], "dns_suffix_list": ["example.com"],
    })
    return


def test_myt455_windows_dns_maps_to_adapters_and_global_settings() -> None:
    client = _customization_client(nics=[{"nic": "4000"}])
    spec = VmGuestCustomizationSpec(hostname="web1", dns_servers=["10.0.0.2"])
    client.Guest.apply_guest_customization_spec(
        vm="vm-1", spec=spec, guest_os_family="windows",
    )
    sent = _sent_customization_spec(client)
    testbase.assert_equal(sorted(sent["configuration_spec"].keys()), ["windows_config"])
    testbase.assert_equal(sent["interfaces"], [
        {"adapter": {
            "ipv4": {"type": "DHCP"},
            "windows": {"dns_servers": ["10.0.0.2"]},
        }},
    ])
    testbase.assert_equal(sent["global_DNS_settings"], {"dns_servers": ["10.0.0.2"]})
    return


def test_myt455_windows_static_network_maps_to_interfaces() -> None:
    client = _customization_client(nics=[{"nic": "4000"}, {"nic": "4001"}])
    spec = VmGuestCustomizationSpec(hostname="web1", network_configs=[_STATIC_NIC_1])
    client.Guest.apply_guest_customization_spec(
        vm="vm-1", spec=spec, guest_os_family="windows",
    )
    sent = _sent_customization_spec(client)
    testbase.assert_equal(sent["interfaces"][0], {"adapter": {"ipv4": {"type": "DHCP"}}})
    testbase.assert_equal(sent["interfaces"][1]["adapter"]["ipv4"]["ip_address"], "10.0.0.5")
    return


def test_myt455_linux_network_with_ssh_keys_is_refused_before_http() -> None:
    client = _customization_client(nics=[{"nic": "4000"}, {"nic": "4001"}])
    spec = VmGuestCustomizationSpec(
        hostname="web1", dns_search=["example.com"],
        network_configs=[_STATIC_NIC_1], ssh_authorized_keys=["ssh-ed25519 AAAA me"],
    )
    with testbase.raises(SemanticError):
        client.Guest.apply_guest_customization_spec(
            vm="vm-1", spec=spec, guest_os_family="linux",
        )
    testbase.assert_false(client._session.get.called)
    testbase.assert_false(client._session.put.called)
    return


def test_myt455_linux_network_without_domain_is_refused_before_http() -> None:
    client = _customization_client(nics=[{"nic": "4000"}, {"nic": "4001"}])
    spec = VmGuestCustomizationSpec(hostname="web1", network_configs=[_STATIC_NIC_1])
    with testbase.raises(SemanticError):
        client.Guest.apply_guest_customization_spec(
            vm="vm-1", spec=spec, guest_os_family="linux",
        )
    testbase.assert_false(client._session.get.called)
    testbase.assert_false(client._session.put.called)
    return


def test_myt455_nic_index_beyond_the_vm_adapters_is_refused() -> None:
    client = _customization_client(nics=[{"nic": "4000"}])
    spec = VmGuestCustomizationSpec(
        hostname="web1", dns_search=["example.com"], network_configs=[_STATIC_NIC_1],
    )
    with testbase.raises(SemanticError):
        client.Guest.apply_guest_customization_spec(
            vm="vm-1", spec=spec, guest_os_family="linux",
        )
    testbase.assert_false(client._session.put.called)
    return


def test_myt455_duplicate_nic_index_is_refused() -> None:
    with testbase.raises(SemanticError):
        build_adapter_settings(network_configs=[
            {"nic_index": 0, "mode": "DHCP"}, {"nic_index": 0, "mode": "DHCP"},
        ])
    return


def test_myt455_static_ipv6_address_is_mapped() -> None:
    settings = build_adapter_settings(network_configs=[{
        "nic_index": 0, "mode": "DHCP", "ipv6_address": "fd00::5",
        "ipv6_prefix": 64, "ipv6_gateway": "fd00::1",
    }])
    testbase.assert_equal(settings[0], {
        "ipv4": {"type": "DHCP"},
        "ipv6": {
            "type": "STATIC",
            "ipv6": [{"ip_address": "fd00::5", "prefix": 64}],
            "gateways": ["fd00::1"],
        },
    })
    return


def test_myt455_ipv6_prefix_without_address_is_refused() -> None:
    with testbase.raises(SemanticError):
        build_adapter_settings(network_configs=[
            {"nic_index": 0, "mode": "DHCP", "ipv6_prefix": 64},
        ])
    return


# ----------------------------------------------------------------------
# MYT-103: power action tokens and the vm_id keyword
# ----------------------------------------------------------------------

def test_myt103_power_on_sends_rest_action_start() -> None:
    client = _make_client()
    client._session.post.return_value = _resp(204, raise_value_error=True)
    spec = VmPowerActionSpec(action=VmPowerAction.POWER_ON.value)
    client.Vm.power(vmid="vm-1", spec=spec)
    url = client._session.post.call_args.args[0]
    sent = client._session.post.call_args.kwargs.get("params", {})
    testbase.assert_true(url.endswith("/api/vcenter/vm/vm-1/power"))
    testbase.assert_equal(sent.get("action"), "start")
    return


def test_myt103_power_accepts_vm_id_keyword_like_rest_of_group() -> None:
    client = _make_client()
    client._session.post.return_value = _resp(204, raise_value_error=True)
    client.Vm.power(vm_id="vm-1", spec=VmPowerActionSpec(action="start"))
    testbase.assert_equal(client._session.post.call_args.kwargs["params"], {"action": "start"})
    return


def test_myt103_guest_shutdown_uses_guest_power_route() -> None:
    client = _make_client()
    client._session.post.return_value = _resp(204, raise_value_error=True)
    spec = VmPowerActionSpec(action=VmPowerAction.GUEST_SHUTDOWN.value)
    client.Vm.power(vm_id="vm-1", spec=spec)
    url = client._session.post.call_args.args[0]
    testbase.assert_true(url.endswith("/api/vcenter/vm/vm-1/guest/power"))
    testbase.assert_equal(client._session.post.call_args.kwargs["params"], {"action": "shutdown"})
    return


def test_myt103_unknown_power_action_raises() -> None:
    client = _make_client()
    with testbase.raises(SemanticError):
        client.Vm.power(vm_id="vm-1", spec=VmPowerActionSpec(action="BOGUS"))
    testbase.assert_false(client._session.post.called)
    return


# ----------------------------------------------------------------------
# MYT-104: synchronous answers give completed handles, never task polls
# ----------------------------------------------------------------------

def test_myt104_power_204_does_not_produce_task_id_braces() -> None:
    client = _make_client()
    client._session.post.return_value = _resp(204, raise_value_error=True)
    handle = client.Vm.power(vm_id="vm-1", spec=VmPowerActionSpec(action="start"))
    testbase.assert_equal(handle.task_id(), "")
    testbase.assert_true(handle.is_done())
    return


def test_myt104_power_204_wait_makes_no_task_poll() -> None:
    client = _make_client()
    client._session.post.return_value = _resp(204, raise_value_error=True)
    client._session.get.return_value = _resp(404, {"error_type": "NOT_FOUND"})
    handle = client.Vm.power(vm_id="vm-1", spec=VmPowerActionSpec(action="start"))
    handle.wait(aspects=DEFAULT_VSPHERE_ASPECTS)
    testbase.assert_false(client._session.get.called)
    return


def test_myt104_create_exposes_new_vm_id_without_polling() -> None:
    from ccai.restclient.vsphere.specs.vmcreate import VmCreateSpec
    client = _make_client()
    client._session.post.return_value = _resp(201, "vm-42")
    handle = client.Vm.create(spec=VmCreateSpec(name="n", guest_OS="OTHER_LINUX_64"))
    result = handle.wait(aspects=DEFAULT_VSPHERE_ASPECTS)
    testbase.assert_equal(handle.resource_id, "vm-42")
    testbase.assert_equal(result.payload, "vm-42")
    testbase.assert_false(client._session.get.called)
    return


def test_myt104_failed_deployment_result_raises_on_wait() -> None:
    from ccai.restclient.vsphere.specs.contentdeploy import ContentDeploySpec
    from ccai.restclient.vsphere.specs.vmplacement import VmPlacementSpec
    client = _make_client()
    client._session.post.return_value = _resp(
        200, {"succeeded": False, "error": {"errors": ["no space"]}},
    )
    handle = client.Content.deploy_ovf_item(
        item_id="i-1", target=VmPlacementSpec(cluster="c"),
        deploy_spec=ContentDeploySpec(target_vm_name="v"),
    )
    with testbase.raises(VSphereTaskFailedError):
        handle.wait(aspects=DEFAULT_VSPHERE_ASPECTS)
    return


# ----------------------------------------------------------------------
# MYT-179: find_item with bare item ids (documented list response)
# ----------------------------------------------------------------------

def test_myt179_find_item_resolves_name_from_bare_ids() -> None:
    client = _make_client()

    def _get(url, params=None, timeout=None):
        if url.endswith("/api/content/library/item"):
            return _resp(200, ["item-1", "item-2"])
        if url.endswith("/api/content/library/item/item-1"):
            return _resp(200, {"id": "item-1", "library_id": "lib-1", "name": "ubuntu-template", "type": "ovf"})
        if url.endswith("/api/content/library/item/item-2"):
            return _resp(200, {"id": "item-2", "library_id": "lib-1", "name": "other", "type": "ovf"})
        return _resp(404, {})

    client._session.get.side_effect = _get
    item = client.Content.find_item(name="ubuntu-template", library_id="lib-1")
    testbase.assert_equal(item.item_id, "item-1")
    testbase.assert_equal(item.type, "ovf")
    return


# ----------------------------------------------------------------------
# MYT-180: documented IpAddressInfo has no family field
# ----------------------------------------------------------------------

def test_myt180_extract_ip_from_documented_payload() -> None:
    nics = [{
        "mac_address": "00:50:56:aa:bb:cc",
        "ip": {"ip_addresses": [
            {"ip_address": "fe80::1", "prefix_length": 64, "origin": "LINKLAYER", "state": "PREFERRED"},
            {"ip_address": "10.1.2.3", "prefix_length": 24, "origin": "DHCP", "state": "PREFERRED"},
        ]},
    }]
    testbase.assert_equal(_extract_ip(nics=nics, nic_index=0, family="ipv4"), "10.1.2.3")
    testbase.assert_equal(_extract_ip(nics=nics, nic_index=0, family="ipv6"), "fe80::1")
    return


# ----------------------------------------------------------------------
# MYT-239: TLS verification default (decision D2)
# ----------------------------------------------------------------------

def test_myt239_verify_certificate_defaults_true() -> None:
    client = VSphereClient(host="vc.example.com", credential=_cred())
    testbase.assert_true(client._verify_certificate is True)
    return


def test_myt239_verify_certificate_opt_out_still_works() -> None:
    client = VSphereClient(host="vc.example.com", credential=_cred(), verify_certificate=False)
    testbase.assert_true(client._verify_certificate is False)
    return


# ----------------------------------------------------------------------
# MYT-456: event stream hot loop on a filtered-out batch
# ----------------------------------------------------------------------

def test_myt456_filtered_batch_advances_cursor_and_sleeps() -> None:
    calls = []

    def _fetch(last_seen, flt):
        calls.append(last_seen)
        if len(calls) > 4:
            raise AssertionError("hot loop: {} fetches without sleeping".format(len(calls)))
        if last_seen is None:
            return [{"id": "e1", "type": "VmPoweredOnEvent"}]
        return []

    holder = {}

    def _sleep(seconds):
        holder["stream"].close()
        return None

    stream = EventStream(
        fetcher=_fetch, filter=EventFilter(event_types=["VmRemovedEvent"]),
        poll_interval=0.01, sleeper=_sleep,
    )
    holder["stream"] = stream
    with testbase.raises(StopIteration):
        next(stream)
    testbase.assert_equal(calls, [None])
    return


def test_myt456_cursor_passes_filtered_records() -> None:
    calls = []

    def _fetch(last_seen, flt):
        calls.append(last_seen)
        if len(calls) == 1:
            return [{"id": "e1", "type": "Other"}]
        return [{"id": "e2", "type": "VmRemovedEvent"}]

    stream = EventStream(
        fetcher=_fetch, filter=EventFilter(event_types=["VmRemovedEvent"]),
        poll_interval=0.01, sleeper=lambda seconds: None,
    )
    record = next(stream)
    testbase.assert_equal(record.id, "e2")
    testbase.assert_equal(calls, [None, "e1"])
    return


# ----------------------------------------------------------------------
# MYT-457: least-loaded host needs caller loads (D23) and the cluster
# ----------------------------------------------------------------------

def test_myt457_missing_host_loads_raises_configuration_error() -> None:
    client = _make_client()
    with testbase.raises(ConfigurationError):
        client.Inventory.pick_least_loaded_host(cluster="domain-c8")
    testbase.assert_false(client._session.get.called)
    return


def test_myt457_host_without_load_entry_raises_configuration_error() -> None:
    client = _make_client()
    cands = [HostSummary(name="a", host="host-1"), HostSummary(name="b", host="host-2")]
    loads = {"host-1": {"cpu_usage_percent": 1.0, "memory_usage_percent": 1.0}}
    with testbase.raises(ConfigurationError):
        client.Inventory.pick_least_loaded_host(
            cluster="domain-c8", host_loads=loads, candidates=cands,
        )
    return


def test_myt457_host_query_is_scoped_to_cluster() -> None:
    client = _make_client()
    client._session.get.return_value = _resp(200, [
        {"name": "b-host", "host": "host-8", "connection_state": "CONNECTED"},
    ])
    loads = {"host-8": {"cpu_usage_percent": 5.0, "memory_usage_percent": 5.0}}
    result = client.Inventory.pick_least_loaded_host(cluster="domain-c8", host_loads=loads)
    params = client._session.get.call_args.kwargs.get("params") or {}
    testbase.assert_equal(params.get("clusters"), ["domain-c8"])
    testbase.assert_equal(result.host, "host-8")
    return


# ----------------------------------------------------------------------
# MYT-458: relocate / unregister address /api/vcenter/vm/{vm}
# ----------------------------------------------------------------------

def test_myt458_relocate_targets_vm_resource() -> None:
    client = _make_client()
    client._session.post.return_value = _resp(204, raise_value_error=True)
    client.Vm.relocate(vm_id="vm-7", placement={"datastore": "ds-2"})
    url = client._session.post.call_args.args[0]
    body = client._session.post.call_args.kwargs["json"]
    testbase.assert_true(url.endswith("/api/vcenter/vm/vm-7"))
    testbase.assert_equal(body, {"placement": {"datastore": "ds-2"}})
    return


def test_myt458_unregister_targets_vm_resource() -> None:
    client = _make_client()
    client._session.post.return_value = _resp(204, raise_value_error=True)
    client.Vm.unregister(vmid="vm-7")
    url = client._session.post.call_args.args[0]
    testbase.assert_true(url.endswith("/api/vcenter/vm/vm-7"))
    testbase.assert_equal(client._session.post.call_args.kwargs["params"], {"action": "unregister"})
    return


# ----------------------------------------------------------------------
# MYT-459: an expired session is re-minted once, as the aspects allow
# ----------------------------------------------------------------------

def _stale_client(stale_status=401):
    client = VSphereClient(host="vc.example.com", credential=_cred())
    stale = MagicMock()
    stale.get.return_value = _resp(stale_status, {"error_type": "UNAUTHENTICATED"})
    fresh = MagicMock()
    fresh.get.return_value = _resp(200, [])
    client._session = stale
    client._auth_token = "old"
    mints = []

    def _auth():
        mints.append(1)
        client._session = fresh
        client._auth_token = "new"
        return None

    return client, fresh, mints, _auth


def test_myt459_expired_session_is_reminted_once() -> None:
    client, fresh, mints, auth = _stale_client()
    with patch.object(client, "authenticate", side_effect=auth):
        result = client.Vm.list()
    testbase.assert_equal(result, [])
    testbase.assert_equal(len(mints), 1)
    return


def test_myt459_reauthenticate_false_propagates() -> None:
    client, fresh, mints, auth = _stale_client()
    with patch.object(client, "authenticate", side_effect=auth):
        with testbase.raises(HttpUnAuthorizedError):
            client.Vm.list(aspects=AspectsVSphere(reauthenticate=False))
    testbase.assert_equal(len(mints), 0)
    return


def test_myt459_forbidden_is_not_reauthenticated() -> None:
    client, fresh, mints, auth = _stale_client(stale_status=403)
    with patch.object(client, "authenticate", side_effect=auth):
        with testbase.raises(HttpForbiddenError):
            client.Vm.list()
    testbase.assert_equal(len(mints), 0)
    return


def test_myt459_second_401_is_raised() -> None:
    client, fresh, mints, auth = _stale_client()
    fresh.get.return_value = _resp(401, {"error_type": "UNAUTHENTICATED"})
    with patch.object(client, "authenticate", side_effect=auth):
        with testbase.raises(HttpUnAuthorizedError):
            client.Vm.list()
    testbase.assert_equal(len(mints), 1)
    return


# ----------------------------------------------------------------------
# MYT-460: session-mint POST carries the aspects timeouts
# ----------------------------------------------------------------------

def test_myt460_mint_session_token_passes_timeout() -> None:
    session = MagicMock()
    session.post.return_value = _resp(200, {"value": "tok"})
    mint_session_token(
        session=session, base_url="https://vc.example.com",
        credential=_cred(), verify_certificate=True,
        aspects=AspectsVSphere(connection_timeout=4, inactivity_timeout=8),
    )
    testbase.assert_equal(session.post.call_args.kwargs.get("timeout"), (4, 8))
    return


def test_myt460_authenticate_uses_client_aspects_timeouts() -> None:
    client = VSphereClient(
        host="vc.example.com", credential=_cred(),
        aspects=AspectsVSphere(connection_timeout=3, inactivity_timeout=9),
    )
    session = MagicMock()
    session.headers = {}
    session.post.return_value = _resp(200, {"value": "tok"})
    with patch("ccai.restclient.vsphere.vsphereclient.Session", return_value=session):
        client.authenticate()
    testbase.assert_equal(session.post.call_args.kwargs.get("timeout"), (3, 9))
    return


# ----------------------------------------------------------------------
# MYT-658: documented shapes; unsupported operations deprecated (D23)
# ----------------------------------------------------------------------

def test_myt658_clone_sends_documented_field_names() -> None:
    client = _make_client()
    client._session.post.return_value = _resp(200, "vm-9")
    spec = VmCloneSpec(
        source_vm_id="vm-1", target_name="clone-1", power_on_after=True,
        placement={"folder": "f-1"}, customization_spec_ref="linux-spec",
    )
    client.Vm.clone(spec=spec)
    body = client._session.post.call_args.kwargs["json"]
    testbase.assert_equal(body, {
        "source": "vm-1", "name": "clone-1", "placement": {"folder": "f-1"},
        "power_on": True, "guest_customization_spec": {"name": "linux-spec"},
    })
    return


def test_myt658_category_create_sends_top_level_fields() -> None:
    client = _make_client()
    client._session.get.return_value = _resp(200, [])
    client._session.post.return_value = _resp(201, "cat-1")
    client.Tagging.ensure_category(name="owner")
    body = client._session.post.call_args.kwargs["json"]
    testbase.assert_equal(body["name"], "owner")
    testbase.assert_false("create_spec" in body)
    return


def test_myt658_list_attached_objects_uses_api_path_form() -> None:
    client = _make_client()
    client._session.post.return_value = _resp(200, [])
    client.Tagging.list_attached_objects(tag_id="tag-1")
    url = client._session.post.call_args.args[0]
    testbase.assert_true(url.endswith(
        "/api/cis/tagging/tag-association/tag-1?action=list-attached-objects"
    ), url)
    return


def test_myt658_snapshot_create_is_deprecated() -> None:
    client = _make_client()
    with testbase.raises(SemanticError):
        client.Vm.snapshot_create(vmid="vm-1", spec=VmSnapshotSpec(name="s1"))
    testbase.assert_false(client._session.post.called)
    return


def test_myt658_events_stream_without_fetcher_is_deprecated() -> None:
    client = _make_client()
    with testbase.raises(SemanticError):
        client.Events.stream(filter=EventFilter())
    testbase.assert_false(client._session.get.called)
    return


def test_myt803_local_ovf_is_never_read_into_memory() -> None:
    from ccai.restclient.vsphere.specs.ovfdeploy import OvfDeploySpec
    from ccai.restclient.vsphere.specs.vmplacement import VmPlacementSpec
    client = _make_client()
    with patch("builtins.open") as opener:
        with testbase.raises(SemanticError):
            client.Ovf.deploy_from_local_ovf(
                ovf_path="/tmp/x.ova", target=VmPlacementSpec(),
                deploy_spec=OvfDeploySpec(target_vm_name="v"),
            )
    testbase.assert_false(opener.called)
    testbase.assert_false(client._session.post.called)
    return


# ----------------------------------------------------------------------
# MYT-804: scoped client keeps port, scheme, headers and aspects
# ----------------------------------------------------------------------

def _peer_of(client):
    linked = [LinkedVCenterRecord(uuid="peer", hostname="vc2.example.com", is_local=False)]
    rtnval = build_scoped_client(client=client, uuid="peer", linked=linked)
    return rtnval


def test_myt804_scoped_client_keeps_port_and_scheme() -> None:
    client = VSphereClient(
        host="vc1.example.com", credential=_cred(), port=8443, scheme="http",
    )
    peer = _peer_of(client)
    testbase.assert_equal(peer._host_url, "http://vc2.example.com:8443")
    return


def test_myt804_scoped_client_keeps_default_aspects_and_headers() -> None:
    custom = AspectsVSphere(completion_timeout=1234)
    client = VSphereClient(
        host="vc1.example.com", credential=_cred(), aspects=custom,
        headers={"X-Trace": "1"},
    )
    peer = _peer_of(client)
    testbase.assert_true(peer._aspects is custom)
    testbase.assert_equal(peer.headers, {"X-Trace": "1"})
    return


# ----------------------------------------------------------------------
# MYT-805: cancel raises on non-2xx answers
# ----------------------------------------------------------------------

def test_myt805_cancel_raises_on_server_error() -> None:
    client = _make_client()
    client._session.post.return_value = _resp(500, {"error_type": "ERROR"})
    handle = VSphereTaskHandle(task_id="task-1", client=client)
    with testbase.raises(HttpInternalServerError):
        handle.cancel(aspects=DEFAULT_VSPHERE_ASPECTS)
    return


def test_myt805_cancel_raises_on_expired_session() -> None:
    client = _make_client()
    client._session.post.return_value = _resp(401, {"error_type": "UNAUTHENTICATED"})
    handle = VSphereTaskHandle(task_id="task-1", client=client)
    with testbase.raises(HttpUnAuthorizedError):
        handle.cancel(aspects=AspectsVSphere(reauthenticate=False))
    return


# ----------------------------------------------------------------------
# MYT-668: identifiers percent-encoded in URL paths
# ----------------------------------------------------------------------

def test_myt668_vm_id_is_percent_encoded_in_path() -> None:
    client = _make_client()
    url = client.Vm.compose_url(parts=["my vm#1"])
    testbase.assert_true(url.endswith("/api/vcenter/vm/my%20vm%231"), url)
    return


def test_myt668_guest_leaf_vm_id_is_percent_encoded() -> None:
    client = _make_client()
    client._session.get.return_value = _resp(200, [])
    client.Guest.get_guest_networking(vm="vm/../../x")
    url = client._session.get.call_args.args[0]
    testbase.assert_true(
        url.endswith("/api/vcenter/vm/vm%2F..%2F..%2Fx/guest/networking/interfaces"), url,
    )
    return


def test_myt668_task_id_is_percent_encoded_in_poll() -> None:
    client = _make_client()
    client._session.get.return_value = _resp(200, {"status": "SUCCEEDED"})
    handle = VSphereTaskHandle(task_id="t/1?x", client=client)
    handle.status(aspects=DEFAULT_VSPHERE_ASPECTS)
    url = client._session.get.call_args.args[0]
    testbase.assert_true(url.endswith("/api/cis/tasks/t%2F1%3Fx"), url)
    return
