"""Function-mode adapter: connects the research function to the platform. The logic stays in
research.py; this only reshapes the platform's inputs into what that function expects."""

from research import momentum_12_1
from runner.alpha_model import AlphaModel


class Momentum121(AlphaModel):
    def generate(self, inputs, params):
        returns = inputs.pivot(index="date", columns="security_id", values="ret_1d")
        return momentum_12_1(returns, params["lookback_months"], params["skip_months"])
