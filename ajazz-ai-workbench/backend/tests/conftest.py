"""Register shared integration fixtures before pytest collects their test modules."""

pytest_plugins = ("test_auth_local_services", "test_gateway_calls", "test_gateway_deployment")
