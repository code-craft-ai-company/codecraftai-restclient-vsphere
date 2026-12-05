"""
    .. module:: ovfgroup
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: OVF API group for :class:`VSphereClient`.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from ccai.restclient.vsphere.apigroups.basegroup import (
    BaseGroup,
    raise_unsupported_operation,
)
from ccai.restclient.vsphere.aspectsvsphere import (
    AspectsVSphere,
    DEFAULT_VSPHERE_ASPECTS,
)
from ccai.restclient.vsphere.model.ovf import OvfDescriptor
from ccai.restclient.vsphere.specs.ovfdeploy import OvfDeploySpec
from ccai.restclient.vsphere.specs.vmplacement import VmPlacementSpec
from ccai.restclient.vsphere.vspheretaskhandle import VSphereTaskHandle


_LIBRARY_ROUTE_REMEDY = (
    "create a content-library item from the OVF/OVA "
    "(POST /api/vcenter/ovf/library-item?action=create or a library upload "
    "session) and deploy it with ContentGroup.deploy_ovf_item "
    "(POST /api/vcenter/ovf/library-item/{id}?action=deploy)."
)


class OvfGroup(BaseGroup):
    """
        OVF operations (``/api/vcenter/ovf``).

        The vSphere Automation REST API deploys OVF/OVA content only
        through content-library items (``ContentGroup.deploy_ovf_item``).
        The URL-source deploy, local-file import and descriptor-parse
        operations of this group used endpoints that do not exist, so they
        are deprecated and raise :class:`SemanticError` (decision D23,
        MYT-658); reimplementing them over a library item is a follow-up.
    """

    BASE_LEAF = "/api/vcenter/ovf"
    DEPLOY_FROM_URL_LEAF = "/api/vcenter/ovf/deploy-from-url"
    DEPLOY_FROM_LOCAL_LEAF = "/api/vcenter/ovf/import"
    PARSE_DESCRIPTOR_LEAF = "/api/vcenter/ovf/parse"

    def parse_descriptor(
        self,
        *,
        source: str,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> OvfDescriptor:
        """
            Deprecated: ``POST /api/vcenter/ovf/parse`` is not part of the
            vSphere Automation REST API, so this method always raises.

            :param source: URL or local path.
            :param aspects: Behaviour controls.

            :returns: Never returns.

            :raises: SemanticError
        """
        _ = (source, aspects)
        raise_unsupported_operation(
            operation="OvfGroup.parse_descriptor",
            endpoint="POST " + self.PARSE_DESCRIPTOR_LEAF,
            remedy="read the descriptor of a library item with "
                   "POST /api/vcenter/ovf/library-item/{id}?action=filter.",
        )
        return None

    def deploy_from_url(
        self,
        *,
        url: str,
        target: VmPlacementSpec,
        deploy_spec: OvfDeploySpec,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VSphereTaskHandle:
        """
            Deprecated: ``POST /api/vcenter/ovf/deploy-from-url`` is not
            part of the vSphere Automation REST API, so this method always
            raises.

            :param url: HTTP(S) or file URL.
            :param target: :class:`VmPlacementSpec`.
            :param deploy_spec: :class:`OvfDeploySpec`.
            :param aspects: Behaviour controls.

            :returns: Never returns.

            :raises: SemanticError
        """
        _ = (url, target, deploy_spec, aspects)
        raise_unsupported_operation(
            operation="OvfGroup.deploy_from_url",
            endpoint="POST " + self.DEPLOY_FROM_URL_LEAF,
            remedy=_LIBRARY_ROUTE_REMEDY,
        )
        return None

    def deploy_from_local_ovf(
        self,
        *,
        ovf_path: str,
        target: VmPlacementSpec,
        deploy_spec: OvfDeploySpec,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
    ) -> VSphereTaskHandle:
        """
            Deprecated: ``POST /api/vcenter/ovf/import`` is not part of the
            vSphere Automation REST API, so this method always raises
            (before reading the file).

            :param ovf_path: Absolute filesystem path to the OVF/OVA.
            :param target: :class:`VmPlacementSpec`.
            :param deploy_spec: :class:`OvfDeploySpec`.
            :param aspects: Behaviour controls.

            :returns: Never returns.

            :raises: SemanticError
        """
        _ = (ovf_path, target, deploy_spec, aspects)
        raise_unsupported_operation(
            operation="OvfGroup.deploy_from_local_ovf",
            endpoint="POST " + self.DEPLOY_FROM_LOCAL_LEAF,
            remedy=_LIBRARY_ROUTE_REMEDY,
        )
        return None
