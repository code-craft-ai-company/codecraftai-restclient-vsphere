"""
    .. module:: vmgroup
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Virtual machine API group for :class:`VSphereClient`.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


import os
import time

from typing import Callable, List, Optional

from http import HTTPStatus

from ccai.errors.exceptions import SemanticError
from ccai.errors.raising import raise_for_http_status

from ccai.restclient.vsphere.apigroups.basegroup import (
    BaseGroup,
    raise_unsupported_operation,
)
from ccai.restclient.vsphere.apigroups.waiters import VSphereWaitTimeoutError
from ccai.restclient.vsphere.aspectsvsphere import (
    AspectsVSphere,
    DEFAULT_VSPHERE_ASPECTS,
)
from ccai.restclient.vsphere.enums.powerstate import PowerState
from ccai.restclient.vsphere.model.summary import (
    DatacenterSummary,
    FolderSummary,
)
from ccai.restclient.vsphere.model.vm import (
    VirtualMachineInfo,
    VirtualMachineSummary,
)
from ccai.restclient.vsphere.specs.vmcreate import VmCreateSpec
from ccai.restclient.vsphere.specs.vmclone import VmCloneSpec
from ccai.restclient.vsphere.specs.vmpoweraction import VmPowerActionSpec
from ccai.restclient.vsphere.specs.vmsnapshot import VmSnapshotSpec
from ccai.restclient.vsphere.vspheretaskhandle import (
    VSphereTaskHandle,
    handle_for_synchronous_response,
)
from ccai.restclient.vsphere.reauthenticatingsession import ReauthenticatingSession


# VmPowerAction values (and the REST tokens themselves) mapped to the
# vCenter route and ``action`` token.  Hard power actions are
# ``POST /api/vcenter/vm/{vm}/power?action=start|stop|suspend|reset``;
# guest-OS actions are ``POST /api/vcenter/vm/{vm}/guest/power?action=
# shutdown|reboot|standby`` and need VMware Tools.
_POWER_ROUTE = ("power",)
_GUEST_POWER_ROUTE = ("guest", "power")

_POWER_ACTION_MAP = {
    "POWER_ON": (_POWER_ROUTE, "start"),
    "POWER_OFF": (_POWER_ROUTE, "stop"),
    "SUSPEND": (_POWER_ROUTE, "suspend"),
    "RESET": (_POWER_ROUTE, "reset"),
    "GUEST_SHUTDOWN": (_GUEST_POWER_ROUTE, "shutdown"),
    "GUEST_REBOOT": (_GUEST_POWER_ROUTE, "reboot"),
    "start": (_POWER_ROUTE, "start"),
    "stop": (_POWER_ROUTE, "stop"),
    "suspend": (_POWER_ROUTE, "suspend"),
    "reset": (_POWER_ROUTE, "reset"),
    "shutdown": (_GUEST_POWER_ROUTE, "shutdown"),
    "reboot": (_GUEST_POWER_ROUTE, "reboot"),
    "standby": (_GUEST_POWER_ROUTE, "standby"),
}


class VmGroup(BaseGroup):
    """
        Operations on virtual machines (``/api/vcenter/vm``).
    """

    BASE_LEAF = "/api/vcenter/vm"

    def create(
        self,
        *,
        spec: VmCreateSpec,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VSphereTaskHandle:
        """
            Create a new virtual machine.

            :param spec: Aggregate VM-create spec.
            :param aspects: Behaviour controls.

            :returns: A completed :class:`VSphereTaskHandle`; vCenter
                creates the VM before answering and the handle's
                ``resource_id`` (and ``task_id()``) is the new VM id.
        """
        client = self.client
        url = self.compose_url()
        payload = spec.to_dict()
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.post(url, json=payload, timeout=aspects.completion_timeout)
        if resp.status_code not in (HTTPStatus.OK, HTTPStatus.ACCEPTED, HTTPStatus.CREATED):
            raise_for_http_status(resp.status_code, resp.content, url, context="VmGroup.create")
        rtnval = handle_for_synchronous_response(client=client, resp=resp)
        return rtnval

    def clone(
        self,
        *,
        spec: VmCloneSpec,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VSphereTaskHandle:
        """
            Clone an existing VM.

            :param spec: Clone spec.
            :param aspects: Behaviour controls.

            :returns: A completed :class:`VSphereTaskHandle`; vCenter
                clones the VM before answering and the handle's
                ``resource_id`` (and ``task_id()``) is the new VM id.
        """
        client = self.client
        url = self.compose_url()
        payload = _clone_request_body(spec=spec)
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.post(url, json=payload, params={"action": "clone"}, timeout=aspects.completion_timeout)
        if resp.status_code not in (HTTPStatus.OK, HTTPStatus.ACCEPTED, HTTPStatus.CREATED):
            raise_for_http_status(resp.status_code, resp.content, url, context="VmGroup.clone")
        rtnval = handle_for_synchronous_response(client=client, resp=resp)
        return rtnval

    def delete(
        self,
        *,
        id: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> None:
        """
            Delete a VM.

            :param id: VM identifier.
            :param aspects: Behaviour controls.

            :returns: ``None``
        """
        client = self.client
        url = self.compose_url(parts=[id])
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.delete(url, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK and resp.status_code != HTTPStatus.NO_CONTENT:
            raise_for_http_status(resp.status_code, resp.content, url, context="VmGroup.delete")
        return None

    def get(
        self,
        *,
        id: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VirtualMachineInfo:
        """
            Retrieve VM detail.

            :param id: VM identifier.
            :param aspects: Behaviour controls.

            :returns: A :class:`VirtualMachineInfo`.
        """
        client = self.client
        url = self.compose_url(parts=[id])
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.get(url, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(resp.status_code, resp.content, url, context="VmGroup.get")
        body = resp.json()
        rtnval = VirtualMachineInfo.from_dict(body)
        return rtnval

    def get_summary_by_name(
        self,
        *,
        name: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> Optional[VirtualMachineSummary]:
        """
            Retrieve the first VM summary whose name matches.

            :param name: VM display name.
            :param aspects: Behaviour controls.

            :returns: A :class:`VirtualMachineSummary` or ``None``.
        """
        found = None
        records = self.list(aspects=aspects)
        for record in records:
            if record.name == name:
                found = record
                break
        rtnval = found
        return rtnval

    def list(
        self,
        *,
        datacenters: Optional[List[DatacenterSummary]] = None,
        parent_folders: Optional[List[FolderSummary]] = None,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> List[VirtualMachineSummary]:
        """
            List VMs, optionally filtered.

            :param datacenters: Optional datacenter filter list.
            :param parent_folders: Optional parent folder filter list.
            :param aspects: Behaviour controls.

            :returns: List of :class:`VirtualMachineSummary`.
        """
        client = self.client
        url = self.compose_url()

        params = {}
        if datacenters is not None:
            params["datacenters"] = [dc.datacenter for dc in datacenters]
        elif client.filter_state.datacenter is not None:
            params["datacenters"] = [client.filter_state.datacenter]

        if parent_folders is not None:
            params["folders"] = [pf.folder for pf in parent_folders]
        elif client.filter_state.folder is not None:
            params["folders"] = [client.filter_state.folder]

        sorted_params = self.sort_params(params=params)

        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.get(url, params=sorted_params, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(resp.status_code, resp.content, url, context="VmGroup.list")
        body = resp.json()
        rtnval = [VirtualMachineSummary.from_dict(item) for item in body]
        return rtnval

    def register(
        self,
        *,
        name: str,
        storage: dict,
        placement: Optional[dict] = None,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> dict:
        """
            Register an existing VM with vCenter.

            :param name: VM name.
            :param storage: Storage description.
            :param placement: Optional placement description.
            :param aspects: Behaviour controls.

            :returns: Raw response payload.
        """
        client = self.client
        url = self.compose_url()
        body = {"name": name}
        body.update(storage)
        if placement is not None:
            body.update(placement)
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.post(url, json=body, params={"action": "register"}, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(resp.status_code, resp.content, url, context="VmGroup.register")
        rtnval = resp.json()
        return rtnval

    def relocate(
        self,
        *,
        vm_id: str,
        path: Optional[str] = None,
        disks: Optional[dict] = None,
        placement: Optional[dict] = None,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> dict:
        """
            Relocate a VM (``POST /api/vcenter/vm/{vm}?action=relocate``).

            :param vm_id: Identifier of the VM to relocate.
            :param path: Optional new datastore path (sent as ``path``
                when given, as before).
            :param disks: Optional disk relocation map, sent as the
                RelocateSpec ``disks`` field.
            :param placement: Optional placement, sent as the
                RelocateSpec ``placement`` field.
            :param aspects: Behaviour controls.

            :returns: Raw response payload, or an empty dict when vCenter
                answers without a body (204).
        """
        client = self.client
        url = self.compose_url(parts=[vm_id])
        body = {}
        if path is not None:
            body["path"] = path
        if disks is not None:
            body["disks"] = disks
        if placement is not None:
            body["placement"] = placement
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.post(url, json=body, params={"action": "relocate"}, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK and resp.status_code != HTTPStatus.NO_CONTENT:
            raise_for_http_status(resp.status_code, resp.content, url, context="VmGroup.relocate")
        rtnval = {}
        if resp.status_code == HTTPStatus.OK:
            rtnval = resp.json()
        return rtnval

    def unregister(
        self,
        *,
        vmid: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> None:
        """
            Unregister a VM from vCenter
            (``POST /api/vcenter/vm/{vm}?action=unregister``).

            :param vmid: VM identifier.
            :param aspects: Behaviour controls.

            :returns: ``None``
        """
        client = self.client
        url = self.compose_url(parts=[vmid])
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.post(
            url,
            params={"action": "unregister"},
            timeout=aspects.completion_timeout,
        )
        if resp.status_code != HTTPStatus.OK and resp.status_code != HTTPStatus.NO_CONTENT:
            raise_for_http_status(resp.status_code, resp.content, url, context="VmGroup.unregister")
        return None

    def power(
        self,
        *,
        vmid: Optional[str] = None,
        spec: VmPowerActionSpec,
        vm_id: Optional[str] = None,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VSphereTaskHandle:
        """
            Apply a discrete power action to a VM.

            :class:`VmPowerAction` values map to the vCenter tokens:
            ``POWER_ON``/``POWER_OFF``/``SUSPEND``/``RESET`` to
            ``POST /api/vcenter/vm/{vm}/power?action=start|stop|suspend|reset``
            and ``GUEST_SHUTDOWN``/``GUEST_REBOOT`` to
            ``POST /api/vcenter/vm/{vm}/guest/power?action=shutdown|reboot``.
            The REST tokens themselves (and ``standby``) are accepted too.

            :param vmid: VM identifier.
            :param spec: A :class:`VmPowerActionSpec`.
            :param vm_id: VM identifier; alias of ``vmid`` matching the
                rest of the group.  Pass one of the two.
            :param aspects: Behaviour controls.

            :returns: A completed :class:`VSphereTaskHandle` (vCenter
                applies the action before answering 204).

            :raises: SemanticError
        """
        target_vm = _resolve_vm_keyword(vmid=vmid, vm_id=vm_id, operation="VmGroup.power")

        action = spec.action
        if hasattr(action, "value"):
            action = action.value
        if action not in _POWER_ACTION_MAP:
            err_msg_lines = [
                "VmGroup.power got an unknown power action.",
                "GOT: {!r}".format(spec.action),
                "EXPECTED: a VmPowerAction value or one of {}".format(
                    sorted(key for key in _POWER_ACTION_MAP if key.islower())
                ),
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise SemanticError(err_msg)
        route, token = _POWER_ACTION_MAP[action]

        client = self.client
        url = self.compose_url(parts=[target_vm] + list(route))
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.post(
            url,
            params={"action": token},
            timeout=aspects.completion_timeout,
        )
        if resp.status_code not in (HTTPStatus.OK, HTTPStatus.ACCEPTED, HTTPStatus.NO_CONTENT):
            raise_for_http_status(resp.status_code, resp.content, url, context="VmGroup.power")
        rtnval = handle_for_synchronous_response(client=client, resp=resp)
        return rtnval

    def get_power_state(
        self,
        *,
        vm: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> PowerState:
        """
            Read the current power state of a VM.

            :param vm: VM identifier.
            :param aspects: Behaviour controls.

            :returns: The current :class:`PowerState`.
        """
        client = self.client
        url = self.compose_url(parts=[vm, "power"])
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.get(url, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(resp.status_code, resp.content, url, context="VmGroup.get_power_state")
        body = resp.json()
        if isinstance(body, dict):
            raw_state = body.get("state")
            if raw_state is None:
                raw_state = body.get("power_state")
        else:
            raw_state = body
        if raw_state is None:
            err_msg_lines = [
                "VmGroup.get_power_state could not parse the power state.",
                "VM: {}".format(vm),
                "BODY: {!r}".format(body),
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise ValueError(err_msg)
        rtnval = PowerState(raw_state)
        return rtnval

    def wait_for_power_state(
        self,
        *,
        vm: str,
        desired: PowerState,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
        state_fetcher: Optional[Callable[[str], PowerState]] = None,
        sleeper: Optional[Callable[[float], None]] = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> PowerState:
        """
            Poll the power state of a VM until it equals ``desired``.

            The poll cadence is ``aspects.completion_interval``; the
            wall-clock cap is ``aspects.completion_timeout``.  The
            elapsed-time check runs at the top of each iteration so a
            slow GET cannot blow past the timeout.

            :param vm: VM identifier.
            :param desired: Target :class:`PowerState`.
            :param aspects: Behaviour controls.
            :param state_fetcher: Optional injected callable that
                returns the current :class:`PowerState` for a vm-id;
                used by tests to script state sequences without HTTP.
            :param sleeper: Optional override for ``time.sleep``;
                injected by tests.
            :param clock: Optional override for ``time.monotonic``;
                injected by tests.

            :returns: The final :class:`PowerState` (always equal to
                ``desired``).

            :raises: VSphereWaitTimeoutError
        """
        interval = aspects.completion_interval
        timeout = aspects.completion_timeout

        if clock is None:
            clock = time.monotonic
        if sleeper is None:
            sleeper = time.sleep

        if state_fetcher is None:
            def _fetch(vmid: str) -> PowerState:
                inner_rtnval = self.get_power_state(vm=vmid, aspects=aspects)
                return inner_rtnval
            state_fetcher = _fetch

        started = clock()
        last_observed: Optional[PowerState] = None
        rtnval: Optional[PowerState] = None

        while True:
            elapsed = clock() - started
            if elapsed > timeout:
                err_msg_lines = [
                    "VmGroup.wait_for_power_state timed out.",
                    "VM: {}".format(vm),
                    "DESIRED: {}".format(desired.value),
                    "TIMEOUT: {}s".format(timeout),
                    "ELAPSED: {}s".format(elapsed),
                    "LAST OBSERVED: {}".format(
                        last_observed.value if last_observed is not None else "<none>"
                    ),
                ]
                err_msg = os.linesep.join(err_msg_lines)
                raise VSphereWaitTimeoutError(err_msg, observed=last_observed)

            observed = state_fetcher(vm)
            last_observed = observed

            if observed == desired:
                rtnval = observed
                break

            sleeper(interval)

        return rtnval

    def attach_disk(
        self,
        *,
        vm_id: str,
        datastore_id: str,
        size_gb: int,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VSphereTaskHandle:
        """
            Attach a newly-created virtual disk to a VM.

            The disk is created on the supplied datastore at the
            requested capacity.  vCenter performs the attach
            asynchronously, so a task handle is returned.

            :param vm_id: VM identifier.
            :param datastore_id: Datastore the disk is created on.
            :param size_gb: Disk capacity in gigabytes.
            :param aspects: Behaviour controls.

            :returns: A completed :class:`VSphereTaskHandle` whose
                ``resource_id`` (and ``task_id()``) is the new disk id.
        """
        client = self.client
        url = self.compose_url(parts=[vm_id, "hardware", "disk"])
        capacity_bytes = size_gb * 1024 * 1024 * 1024
        payload = {
            "new_vmdk": {
                "capacity": capacity_bytes,
                "storage_policy": None,
            },
            "backing": {
                "type": "VMDK_FILE",
                "datastore": datastore_id,
            },
        }
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.post(url, json=payload, timeout=aspects.completion_timeout)
        if resp.status_code not in (HTTPStatus.OK, HTTPStatus.ACCEPTED, HTTPStatus.CREATED):
            raise_for_http_status(resp.status_code, resp.content, url, context="VmGroup.attach_disk")
        rtnval = handle_for_synchronous_response(client=client, resp=resp)
        return rtnval

    def detach_disk(
        self,
        *,
        vm_id: str,
        disk_id: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VSphereTaskHandle:
        """
            Detach a virtual disk from a VM.

            :param vm_id: VM identifier.
            :param disk_id: Virtual disk identifier.
            :param aspects: Behaviour controls.

            :returns: A completed :class:`VSphereTaskHandle`.
        """
        client = self.client
        url = self.compose_url(parts=[vm_id, "hardware", "disk", disk_id])
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.delete(url, timeout=aspects.completion_timeout)
        if resp.status_code not in (HTTPStatus.OK, HTTPStatus.ACCEPTED, HTTPStatus.NO_CONTENT):
            raise_for_http_status(resp.status_code, resp.content, url, context="VmGroup.detach_disk")
        rtnval = handle_for_synchronous_response(client=client, resp=resp)
        return rtnval

    def list_disks(
        self,
        *,
        vm_id: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> List[dict]:
        """
            List the virtual disks attached to a VM.

            :param vm_id: VM identifier.
            :param aspects: Behaviour controls.

            :returns: A list of raw disk-summary dicts.
        """
        client = self.client
        url = self.compose_url(parts=[vm_id, "hardware", "disk"])
        session = ReauthenticatingSession(client=client, aspects=aspects)
        resp = session.get(url, timeout=aspects.completion_timeout)
        if resp.status_code != HTTPStatus.OK:
            raise_for_http_status(resp.status_code, resp.content, url, context="VmGroup.list_disks")
        body = resp.json()
        rtnval = list(body) if body is not None else []
        return rtnval

    def snapshot_create(
        self,
        *,
        vmid: str,
        spec: VmSnapshotSpec,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VSphereTaskHandle:
        """
            Deprecated: the vSphere Automation REST API has no VM
            snapshot operation (``POST /api/vcenter/vm/{vm}/snapshot``
            does not exist), so this method always raises.

            :param vmid: VM identifier.
            :param spec: A :class:`VmSnapshotSpec`.
            :param aspects: Behaviour controls.

            :returns: Never returns.

            :raises: SemanticError
        """
        _ = (vmid, spec, aspects)
        raise_unsupported_operation(
            operation="VmGroup.snapshot_create",
            endpoint="POST /api/vcenter/vm/{vm}/snapshot",
            remedy="take snapshots through the vSphere Web Services (SOAP) API, "
                   "e.g. VirtualMachine.CreateSnapshot_Task via pyVmomi.",
        )
        return None


def _resolve_vm_keyword(*, vmid: Optional[str], vm_id: Optional[str], operation: str) -> str:
    """
        Resolve the VM identifier passed as ``vmid`` or its alias ``vm_id``.

        :param vmid: Value of the ``vmid`` keyword.
        :param vm_id: Value of the ``vm_id`` keyword.
        :param operation: Operation name for error reporting.

        :returns: The VM identifier.

        :raises: SemanticError when neither or two different values are given.
    """
    if vmid is not None and vm_id is not None and vmid != vm_id:
        err_msg_lines = [
            "{} got different values for vmid and vm_id.".format(operation),
            "VMID: {!r}".format(vmid),
            "VM_ID: {!r}".format(vm_id),
        ]
        err_msg = os.linesep.join(err_msg_lines)
        raise SemanticError(err_msg)

    rtnval = vmid if vmid is not None else vm_id
    if rtnval is None:
        err_msg = "{} requires the VM identifier (vm_id= or vmid=).".format(operation)
        raise SemanticError(err_msg)
    return rtnval


def _clone_request_body(*, spec: VmCloneSpec) -> dict:
    """
        Map a :class:`VmCloneSpec` to the documented clone body of
        ``POST /api/vcenter/vm?action=clone`` (``source``, ``name``,
        ``placement``, ``power_on``, ``guest_customization_spec``).

        :param spec: The clone spec.

        :returns: The request body.
    """
    rtnval = {
        "source": spec.source_vm_id,
        "name": spec.target_name,
    }
    placement = getattr(spec, "placement", None)
    if placement is not None:
        rtnval["placement"] = placement
    power_on = getattr(spec, "power_on_after", None)
    if power_on is not None:
        rtnval["power_on"] = power_on
    customization_ref = getattr(spec, "customization_spec_ref", None)
    if customization_ref is not None:
        rtnval["guest_customization_spec"] = {"name": customization_ref}
    return rtnval
