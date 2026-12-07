from click.testing import CliRunner
from oks_cli.main import cli
from oks_cli.utils import profile_list
from unittest.mock import patch

def test_profile_list_command():
    runner = CliRunner()
    result = runner.invoke(cli, ["profile", "list"])
    assert result.exit_code == 0
    assert "There are no profiles" in result.output

def test_profile_list_command_yaml():
    runner = CliRunner()
    result = runner.invoke(cli, ["profile", "list", "--output", "yaml"])
    assert result.exit_code == 0
    assert "There are no profiles" in result.output

def test_profile_list_command_jsonl():
    runner = CliRunner()
    result = runner.invoke(cli, ["profile", "list", "--output", "json"])
    assert result.exit_code == 0
    assert "There are no profiles" in result.output

def test_profile_list_command_wide():
    runner = CliRunner()
    result = runner.invoke(cli, ["profile", "list", "--output", "wide"])
    assert result.exit_code == 0
    assert "There are no profiles" in result.output

def test_profile_list_command_table():
    runner = CliRunner()
    result = runner.invoke(cli, ["profile", "list", "--output", "table"])
    assert result.exit_code == 0
    assert "There are no profiles" in result.output

def test_profile_add_command():
    runner = CliRunner()
    result = runner.invoke(cli, ["profile", "add", "--region", "eu-west-2", "--access-key", "AK", "--secret-key", "SK"])
    assert result.exit_code == 0
    assert "Profile default has been successfully added" in result.output

def test_profile_add_signature_command():
    runner = CliRunner()

    with patch("oks_cli.profile.set_profile") as mock_set_profile:
        result = runner.invoke(cli, ["profile", "add", "--region", "eu-west-2", "--access-key", "AK", "--secret-key", "SK", "--signature"])

    assert result.exit_code == 0, result.output
    _, obj = mock_set_profile.call_args[0]
    assert obj == {"region_name": "eu-west-2", "type": "signature", "access_key": "AK", "secret_key": "SK"}

def test_profile_add_signature_requires_aksk():
    runner = CliRunner()
    result = runner.invoke(cli, ["profile", "add", "--region", "eu-west-2", "--username", "user", "--password", "pass", "--signature"])
    assert result.exit_code != 0
    assert "--signature requires --access-key and --secret-key" in result.output

def test_profile_add_jwt_boolean():
    runner = CliRunner()

    with patch("oks_cli.profile.set_profile") as mock_set_profile:
        result = runner.invoke(
            cli,
            [
                "profile", "add",
                "--region", "eu-west-2",
                "--access-key", "AK",
                "--secret-key", "SK",
                "--jwt", "true"
            ],
            input="y\n"
        )

        assert result.exit_code == 0

        mock_set_profile.assert_called_once()
        profile_name, obj = mock_set_profile.call_args[0]

        assert profile_name == "default"

        assert isinstance(obj["jwt"], bool)
        assert obj["jwt"] is True

def test_profile_update_command(add_default_profile):
    runner = CliRunner()
    result = runner.invoke(cli, ["profile", "update", "--profile-name", "default", "--region", "cloudgouv-eu-west-1"])
    assert result.exit_code == 0
    assert "Profile default has been successfully updated" in result.output

def test_profile_update_type_command(add_default_profile):
    runner = CliRunner()
    for profile_type in ["signature", "ak/sk"]:
        result = runner.invoke(cli, ["profile", "update", "--profile-name", "default", "--type", profile_type])
        assert result.exit_code == 0, result.output
        profile = profile_list()["default"]
        assert profile["type"] == profile_type
        assert profile["access_key"] == "AK"
        assert profile["secret_key"] == "SK"

def test_profile_update_type_rejects_username_password_profile():
    runner = CliRunner()
    result = runner.invoke(cli, ["profile", "add", "--region", "eu-west-2", "--username", "user", "--password", "pass"])
    assert result.exit_code == 0, result.output

    result = runner.invoke(cli, ["profile", "update", "--profile-name", "default", "--type", "signature"])
    assert result.exit_code != 0
    assert "--type can only change an ak/sk or signature profile" in result.output
    assert profile_list()["default"]["type"] == "username/password"

def test_profile_update_name_command(add_default_profile):
    """Update a profile changing its name"""
    runner = CliRunner()
    result = runner.invoke(cli, ["profile", "update", "--profile-name", "default", "--new-name", "test", "--force"])
    assert result.exit_code == 0
    assert "Profile default has been successfully updated with new name test" in result.output

def test_profile_delete_command(add_default_profile):
    runner = CliRunner()
    result = runner.invoke(cli, ["profile", "delete", "--profile-name", "default", "--force"])
    assert result.exit_code == 0
    assert "Profile default has been successfully deleted" in result.output