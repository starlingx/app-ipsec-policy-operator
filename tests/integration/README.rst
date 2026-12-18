Pod Security Admission integration test
======================================

Install pytest and PyYAML, then run the manifest check from the project
root with ``python3 -m pytest tests/integration/test_psa.py``.

For the live check, use an AIO-DX lab with two eligible nodes, kubectl and
an admin kubeconfig. Upload and apply the app tarball on the test lab and
wait for the app to reach ``applied``. Set ``IPSEC_PSA_TEST_CONTEXT`` to the
lab's kubeconfig context and ``IPSEC_PSA_TEST_PACKAGE`` to the same tarball::

    IPSEC_PSA_TEST_CONTEXT=<context> \
    IPSEC_PSA_TEST_PACKAGE=/path/to/ipsec-policy-operator.tgz \
        python3 -m pytest -v tests/integration/test_psa.py

The test submits the deployed agent pod template using server-side dry
runs in a temporary baseline namespace and the app's privileged
namespace. It cleans up the temporary namespace and verifies that both
agent pods and the manager are Ready.

Record the lab, ISO build, Kubernetes version and app package version
alongside the test results.
