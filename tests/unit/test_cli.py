"""CLI entry point tests."""

import sys
import unittest
from io import StringIO
from unittest.mock import patch

from footnote_mcp import cli


class CliVersionTest(unittest.TestCase):
    def test_version_flag_prints_installed_version_and_exits_zero(self):
        stdout = StringIO()
        with (
            patch.object(cli, "version", return_value="1.2.3"),
            patch.object(sys, "argv", ["footnote-mcp", "--version"]),
            patch.object(sys, "stdout", stdout),
        ):
            with self.assertRaises(SystemExit) as ctx:
                cli.main()
        self.assertEqual(ctx.exception.code, 0)
        self.assertEqual(stdout.getvalue().strip(), "1.2.3")

    def test_no_arguments_starts_stdio_server(self):
        with (
            patch.object(sys, "argv", ["footnote-mcp"]),
            patch("footnote_mcp.transport.stdio.run") as mock_run,
        ):
            cli.main()
        mock_run.assert_called_once_with()
