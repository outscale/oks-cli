from click.testing import CliRunner
from oks_cli.main import cli
from unittest.mock import patch, MagicMock
import copy
import json
import requests

NPL_1 = "NPL-001: Node pool np-1 has no nodes"
NPL_2 = "NPL-002: Node pool np-2 is degraded"
NPL_3 = "NPL-003: Node pool np-3 has custom volumes"

def _response(payload):
    return MagicMock(status_code=200, headers={}, json=lambda: {"ResponseContext": {}, **copy.deepcopy(payload)})

PROJECT = _response({"Projects": [{"id": "12345"}]})
ALL_ISSUES = _response({"Health": {"issues": [NPL_1, NPL_2, NPL_3]}})
UNACKNOWLEDGED_ISSUES = _response({"Health": {"issues": [NPL_1, NPL_3]}})
NONE_ACKNOWLEDGED = _response({"Health": {"issues": [NPL_1, NPL_2, NPL_3]}})
DELETE_CONFIRMATION = _response({"Details": "Acknowledgements removed"})

def _unacknowledged(*issues):
    return _response({"Health": {"issues": list(issues)}})

def _acknowledged(*issues):
    return _response({"AcknowledgedIssues": [{"issue": i, "acknowledged_until": "2026-12-07T09:00:00Z"} for i in issues]})

def _tty():
    fake_sys = MagicMock()
    fake_sys.stdin.isatty.return_value = True
    return fake_sys

@patch("oks_cli.utils.requests.request")
def test_issue_ack_list_command(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "list", "-p", "test"])

    assert result.exit_code == 0
    assert NPL_1 in result.output
    assert NPL_3 in result.output
    assert NPL_2 not in result.output
    assert mock_request.call_args_list[1].args[1].endswith("projects/12345/health")
    assert mock_request.call_count == 3

@patch("oks_cli.utils.requests.request")
def test_issue_ack_list_json(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "list", "-p", "test", "-o", "json"])

    assert result.exit_code == 0
    assert json.loads(result.output) == [
        {"issue": NPL_1, "acknowledged": False},
        {"issue": NPL_3, "acknowledged": False},
    ]
    assert mock_request.call_args_list[1].kwargs["params"] == {"acknowledged": "true"}

@patch("oks_cli.utils.requests.request")
def test_issue_ack_list_acknowledged_only(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "list", "--acknowledged", "-p", "test", "-o", "json"])

    assert result.exit_code == 0
    assert json.loads(result.output) == [{"issue": NPL_2, "acknowledged": True}]

@patch("oks_cli.utils.requests.request")
def test_issue_ack_list_acknowledged_only_text(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "list", "--acknowledged", "-p", "test"])

    assert result.exit_code == 0
    assert f"{NPL_2} (acknowledged)" in result.output
    assert NPL_1 not in result.output
    assert NPL_3 not in result.output

@patch("oks_cli.utils.requests.request")
def test_issue_ack_list_acknowledged_only_empty(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, NONE_ACKNOWLEDGED]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "list", "--acknowledged", "-p", "test"])

    assert result.exit_code == 0
    assert "No acknowledged issues." in result.output

@patch("oks_cli.utils.requests.request")
def test_issue_ack_list_empty(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, _unacknowledged()]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "list", "-p", "test"])

    assert result.exit_code == 0
    assert "No unacknowledged issues." in result.output

@patch("oks_cli.utils.requests.request")
def test_issue_ack_list_cluster(mock_request, add_default_profile):
    mock_request.side_effect = [
        PROJECT,
        _response({"Clusters": [{"id": "67890"}]}),
        ALL_ISSUES,
        UNACKNOWLEDGED_ISSUES,
    ]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "list", "-p", "test", "-c", "test"])

    assert result.exit_code == 0
    assert mock_request.call_args_list[2].args[1].endswith("clusters/67890/health")

@patch("oks_cli.utils.requests.request")
def test_issue_ack_with_issue_option(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES, _acknowledged(NPL_1, NPL_2)]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "-p", "test", "--period", "12h", "--issue", NPL_1])

    assert result.exit_code == 0
    post = mock_request.call_args_list[3]
    assert post.args[0] == "POST"
    assert post.args[1].endswith("projects/12345/health/acknowledged_issues")
    assert post.kwargs["json"] == {"issues": [{"issue": NPL_1, "duration": "12h"}]}
    assert "2026-12-07T09:00:00Z" in result.output

@patch("oks_cli.utils.requests.request")
def test_issue_ack_with_wildcard(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES, _acknowledged(NPL_1, NPL_3)]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "-p", "test", "--issue", "NPL-001: *", "--issue", "NPL-003: *"])

    assert result.exit_code == 0
    post = mock_request.call_args_list[3]
    assert post.kwargs["json"] == {"issues": [{"issue": NPL_1, "duration": "7d"}, {"issue": NPL_3, "duration": "7d"}]}

@patch("oks_cli.utils.requests.request")
def test_issue_ack_error_with_empty_body(mock_request, add_default_profile):
    error_response = MagicMock(status_code=404, reason="Not Found", text="", headers={})
    error_response.raise_for_status.side_effect = requests.exceptions.HTTPError(response=error_response)
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES, error_response]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "-p", "test", "--issue", "NPL-001: *"])

    assert result.exit_code != 0
    assert "404 Not Found on POST" in result.output
    assert "projects/12345/health/acknowledged_issues" in result.output

@patch("oks_cli.utils.requests.request")
def test_issue_ack_id_without_wildcard(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "-p", "test", "--issue", "NPL-001"])

    assert result.exit_code != 0
    assert "Issue 'NPL-001' is not reported" in result.output
    assert mock_request.call_count == 3

@patch("oks_cli.utils.requests.request")
def test_issue_ack_unknown_issue(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "-p", "test", "--issue", "NPL-999: *"])

    assert result.exit_code != 0
    assert "Issue 'NPL-999: *' is not reported" in result.output

def test_issue_ack_invalid_period(add_default_profile):
    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "-p", "test", "--period", "31d"])

    assert result.exit_code != 0
    assert "at most 30 days" in result.output

def test_issue_ack_time_option_removed(add_default_profile):
    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "-p", "test", "--time", "7d"])

    assert result.exit_code != 0
    assert "No such option: --time" in result.output

@patch("oks_cli.issue.questionary.checkbox")
@patch("oks_cli.utils.requests.request")
def test_issue_ack_interactive(mock_request, mock_checkbox, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES, _acknowledged(), _acknowledged(NPL_1)]
    # NPL_2 was acknowledged and gets unchecked, NPL_1 gets checked
    mock_checkbox.return_value.ask.return_value = [NPL_1]

    runner = CliRunner()
    with patch("oks_cli.issue.sys", _tty()):
        result = runner.invoke(cli, ["issue", "ack", "-p", "test", "--period", "7d"])

    assert result.exit_code == 0

    choices = mock_checkbox.call_args.kwargs["choices"]
    assert [c.value for c in choices if c.checked] == [NPL_2]

    delete, post = mock_request.call_args_list[3], mock_request.call_args_list[4]
    assert delete.args[0] == "DELETE"
    assert delete.kwargs["json"] == {"issues": [NPL_2]}
    assert post.args[0] == "POST"
    assert post.kwargs["json"] == {"issues": [{"issue": NPL_1, "duration": "7d"}]}

@patch("oks_cli.issue.questionary.checkbox")
@patch("oks_cli.utils.requests.request")
def test_issue_ack_interactive_no_change(mock_request, mock_checkbox, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES]
    mock_checkbox.return_value.ask.return_value = [NPL_2]

    runner = CliRunner()
    with patch("oks_cli.issue.sys", _tty()):
        result = runner.invoke(cli, ["issue", "ack", "-p", "test"])

    assert result.exit_code == 0
    assert "Nothing to change." in result.output
    assert mock_request.call_count == 3

@patch("oks_cli.utils.requests.request")
def test_issue_ack_without_tty(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "-p", "test"])

    assert result.exit_code != 0
    assert "use --issue" in result.output

@patch("oks_cli.utils.requests.request")
def test_issue_delete_with_issue_option(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES, _acknowledged(), ALL_ISSUES, NONE_ACKNOWLEDGED]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "--delete", "-p", "test", "--issue", NPL_2, "-o", "json"])

    assert result.exit_code == 0
    delete = mock_request.call_args_list[3]
    assert delete.args[0] == "DELETE"
    assert delete.kwargs["json"] == {"issues": [NPL_2]}
    assert json.loads(result.output) == []

@patch("oks_cli.utils.requests.request")
def test_issue_delete_wildcard_only_acknowledged(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES, _acknowledged(), ALL_ISSUES, NONE_ACKNOWLEDGED]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "--delete", "-p", "test", "--issue", "NPL-*"])

    assert result.exit_code == 0
    assert mock_request.call_args_list[3].kwargs["json"] == {"issues": [NPL_2]}

@patch("oks_cli.utils.requests.request")
def test_issue_delete_not_acknowledged(mock_request, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "--delete", "-p", "test", "--issue", NPL_1])

    assert result.exit_code != 0
    assert "is not acknowledged" in result.output

@patch("oks_cli.issue.questionary.checkbox")
@patch("oks_cli.utils.requests.request")
def test_issue_ack_interactive_uncheck_shows_remaining(mock_request, mock_checkbox, add_default_profile):
    # NPL_1 and NPL_2 are acknowledged, NPL_2 gets unchecked
    mock_request.side_effect = [
        PROJECT, ALL_ISSUES, _unacknowledged(NPL_3),
        DELETE_CONFIRMATION,
        ALL_ISSUES, _unacknowledged(NPL_2, NPL_3),
    ]
    mock_checkbox.return_value.ask.return_value = [NPL_1]

    runner = CliRunner()
    with patch("oks_cli.issue.sys", _tty()):
        result = runner.invoke(cli, ["issue", "ack", "-p", "test", "-o", "json"])

    assert result.exit_code == 0
    assert mock_request.call_args_list[3].args[0] == "DELETE"
    assert mock_request.call_args_list[3].kwargs["json"] == {"issues": [NPL_2]}
    assert json.loads(result.output) == [{"issue": NPL_1, "acknowledged_until": None}]

@patch("oks_cli.utils.requests.request")
def test_issue_delete_keeps_expiration_from_response(mock_request, add_default_profile):
    mock_request.side_effect = [
        PROJECT, ALL_ISSUES, _unacknowledged(NPL_3),
        _acknowledged(NPL_1),
        ALL_ISSUES, _unacknowledged(NPL_2, NPL_3),
    ]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "--delete", "-p", "test", "--issue", NPL_2])

    assert result.exit_code == 0
    assert NPL_1 in result.output
    assert "2026-12-07T09:00:00Z" in result.output
    assert NPL_2 not in result.output

@patch("oks_cli.utils.requests.request")
def test_issue_delete_with_confirmation_message(mock_request, add_default_profile):
    mock_request.side_effect = [
        PROJECT, ALL_ISSUES, _unacknowledged(NPL_3),
        DELETE_CONFIRMATION,
        ALL_ISSUES, _unacknowledged(NPL_2, NPL_3),
    ]

    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "--delete", "-p", "test", "--issue", NPL_2])

    assert result.exit_code == 0
    assert NPL_1 in result.output
    assert NPL_2 not in result.output

def test_issue_old_commands_removed(add_default_profile):
    runner = CliRunner()
    for command in ("unack", "delete"):
        result = runner.invoke(cli, ["issue", command, "-p", "test"])

        assert result.exit_code != 0
        assert f"No such command '{command}'" in result.output

def test_issue_ack_period_with_delete(add_default_profile):
    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "ack", "-p", "test", "--delete", "--period", "1h"])

    assert result.exit_code != 0
    assert "--period cannot be used with --delete" in result.output

def test_issue_ack_list_option_removed(add_default_profile):
    runner = CliRunner()
    for option in ("--list", "--acknowledged", "--unacknowledged"):
        result = runner.invoke(cli, ["issue", "ack", "-p", "test", option])

        assert result.exit_code != 0
        assert f"No such option: {option}" in result.output

def test_issue_list_unacknowledged_option_removed(add_default_profile):
    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "list", "-p", "test", "--unacknowledged"])

    assert result.exit_code != 0
    assert "No such option: --unacknowledged" in result.output

def test_issue_list_option_removed(add_default_profile):
    runner = CliRunner()
    result = runner.invoke(cli, ["issue", "--list", "-p", "test"])

    assert result.exit_code != 0
    assert "No such option: --list" in result.output

@patch("oks_cli.issue.questionary.checkbox")
@patch("oks_cli.utils.requests.request")
def test_issue_ack_delete_interactive(mock_request, mock_checkbox, add_default_profile):
    mock_request.side_effect = [PROJECT, ALL_ISSUES, UNACKNOWLEDGED_ISSUES, DELETE_CONFIRMATION, ALL_ISSUES, NONE_ACKNOWLEDGED]
    mock_checkbox.return_value.ask.return_value = [NPL_2]

    runner = CliRunner()
    with patch("oks_cli.issue.sys", _tty()):
        result = runner.invoke(cli, ["issue", "ack", "--delete", "-p", "test"])

    assert result.exit_code == 0
    choices = mock_checkbox.call_args.kwargs["choices"]
    assert [c.value for c in choices] == [NPL_2]
    assert not any(c.checked for c in choices)
    assert mock_request.call_args_list[3].kwargs["json"] == {"issues": [NPL_2]}
