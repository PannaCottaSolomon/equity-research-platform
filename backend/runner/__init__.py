"""The model sandbox: platform code that runs the quants' models. It is baked into every
model image in production and has no access to the database or the message broker.

    contract      the data contract (YAML) and the package digest
    run_model     run one model version and write its alpha vector (the sandbox entry point)
    check_model   the CI checks: contract, leakage audit, parity audit
    make_golden   build the frozen golden inputs and the seed models' golden outputs
"""
