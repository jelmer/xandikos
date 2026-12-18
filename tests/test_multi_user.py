# Xandikos
# Copyright (C) 2016-2017 Jelmer Vernooĳ <jelmer@jelmer.uk>, et al.
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; version 3
# of the License or (at your option) any later version of
# the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston,
# MA  02110-1301, USA.

"""Tests for xandikos.multi_user module."""

import argparse
import contextlib
import io
import logging
import os
import shutil
import tempfile
import unittest
from wsgiref.util import setup_testing_defaults

from xandikos.multi_user import (
    MultiUserFilesystemBackend,
    MultiUserXandikosApp,
    InvalidUsernameError,
    validate_username,
    add_parser,
)
from xandikos.store import (
    STORE_TYPE_ADDRESSBOOK,
    STORE_TYPE_CALENDAR,
    STORE_TYPE_SCHEDULE_INBOX,
)
from xandikos.webdav import ForbiddenError

ALICE_EVENT_PATH = "/alice/calendars/calendar/event.ics"
BOB_EVENT_PATH = "/bob/calendars/calendar/event.ics"


def _event(owner: str) -> bytes:
    return (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "PRODID:-//Xandikos//Tests//EN\r\n"
        "BEGIN:VEVENT\r\n"
        f"UID:{owner}-event@example.com\r\n"
        "DTSTAMP:20260101T000000Z\r\n"
        "DTSTART:20260102T100000Z\r\n"
        f"SUMMARY:{owner}\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    ).encode()


class MultiUserFilesystemBackendTests(unittest.TestCase):
    """Tests for MultiUserFilesystemBackend."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_init_default_paths(self):
        """Test initialization with default path settings."""
        backend = MultiUserFilesystemBackend(self.test_dir)

        self.assertEqual(backend.principal_path_prefix, "/")
        self.assertEqual(backend.principal_path_suffix, "/")
        self.assertTrue(backend.autocreate)

    def test_init_custom_paths(self):
        """Test initialization with custom path settings."""
        backend = MultiUserFilesystemBackend(
            self.test_dir,
            principal_path_prefix="/users/",
            principal_path_suffix="/dav/",
        )

        self.assertEqual(backend.principal_path_prefix, "/users/")
        self.assertEqual(backend.principal_path_suffix, "/dav/")

    def test_init_with_kwargs(self):
        """Test that additional kwargs are passed to parent class."""
        backend = MultiUserFilesystemBackend(
            self.test_dir,
            paranoid=True,
            index_threshold=100,
        )

        self.assertTrue(backend.paranoid)
        self.assertEqual(backend.index_threshold, 100)

    def test_show_principals_on_root_default(self):
        """Test that show_principals_on_root defaults to True."""
        backend = MultiUserFilesystemBackend(self.test_dir)
        self.assertTrue(backend.show_principals_on_root)

    def test_show_principals_on_root_can_be_disabled(self):
        """Test that show_principals_on_root can be set to False."""
        backend = MultiUserFilesystemBackend(
            self.test_dir,
            show_principals_on_root=False,
        )
        self.assertFalse(backend.show_principals_on_root)

    def test_no_default_email(self):
        """Multi-user backends never share a default calendar-user-address."""
        backend = MultiUserFilesystemBackend(self.test_dir)
        self.assertIsNone(backend.default_email)
        backend.set_principal("alice")
        principal = backend.get_principal("/alice/")
        assert principal is not None
        self.assertEqual([], principal.get_calendar_user_address_set())

    def test_create_defaults_off_by_default(self):
        """Principals start out without collections unless asked."""
        backend = MultiUserFilesystemBackend(self.test_dir)
        self.assertFalse(backend.create_defaults)
        backend.set_principal("alice")

        self.assertIsNone(backend.get_resource("/alice/calendars/calendar"))
        self.assertIsNone(backend.get_resource("/alice/contacts/addressbook"))

    def test_create_defaults_seeds_collections(self):
        """create_defaults seeds a calendar, address book and inbox."""
        backend = MultiUserFilesystemBackend(self.test_dir, create_defaults=True)
        self.assertTrue(backend.create_defaults)
        backend.set_principal("alice")

        self.assertIsNotNone(backend.get_resource("/alice/calendars/calendar"))
        self.assertIsNotNone(backend.get_resource("/alice/contacts/addressbook"))
        self.assertIsNotNone(backend.get_resource("/alice/inbox"))

    def test_set_principal_creates_principal(self):
        """Test that set_principal creates a new principal."""
        backend = MultiUserFilesystemBackend(self.test_dir)
        backend.set_principal("alice")

        resource = backend.get_resource("/alice/")
        self.assertIsNotNone(resource)

    def test_set_principal_marks_as_principal(self):
        """Test that set_principal marks the path as a principal."""
        backend = MultiUserFilesystemBackend(self.test_dir)
        backend.set_principal("alice")

        # _mark_as_principal normalizes paths
        self.assertIn("/alice", backend._user_principals)

    def test_set_principal_with_custom_prefix(self):
        """Test set_principal with custom prefix."""
        backend = MultiUserFilesystemBackend(
            self.test_dir, principal_path_prefix="/users/"
        )
        backend.set_principal("bob")

        resource = backend.get_resource("/users/bob/")
        self.assertIsNotNone(resource)
        self.assertIn("/users/bob", backend._user_principals)

    def test_set_principal_with_custom_suffix(self):
        """Test set_principal with custom suffix."""
        backend = MultiUserFilesystemBackend(
            self.test_dir, principal_path_suffix="/principal/"
        )
        backend.set_principal("charlie")

        resource = backend.get_resource("/charlie/principal/")
        self.assertIsNotNone(resource)
        self.assertIn("/charlie/principal", backend._user_principals)

    def test_set_principal_with_custom_prefix_and_suffix(self):
        """Test set_principal with both custom prefix and suffix."""
        backend = MultiUserFilesystemBackend(
            self.test_dir,
            principal_path_prefix="/accounts/",
            principal_path_suffix="/home/",
        )
        backend.set_principal("dave")

        resource = backend.get_resource("/accounts/dave/home/")
        self.assertIsNotNone(resource)
        self.assertIn("/accounts/dave/home", backend._user_principals)

    def test_set_principal_override_prefix(self):
        """Test overriding prefix at method call time."""
        backend = MultiUserFilesystemBackend(self.test_dir)
        backend.set_principal("eve", principal_path_prefix="/special/")

        resource = backend.get_resource("/special/eve/")
        self.assertIsNotNone(resource)
        self.assertIn("/special/eve", backend._user_principals)

    def test_set_principal_override_suffix(self):
        """Test overriding suffix at method call time."""
        backend = MultiUserFilesystemBackend(self.test_dir)
        backend.set_principal("frank", principal_path_suffix="/user/")

        resource = backend.get_resource("/frank/user/")
        self.assertIsNotNone(resource)
        self.assertIn("/frank/user", backend._user_principals)

    def test_set_principal_override_both(self):
        """Test overriding both prefix and suffix at method call time."""
        backend = MultiUserFilesystemBackend(self.test_dir)
        backend.set_principal(
            "grace",
            principal_path_prefix="/custom/",
            principal_path_suffix="/path/",
        )

        resource = backend.get_resource("/custom/grace/path/")
        self.assertIsNotNone(resource)
        self.assertIn("/custom/grace/path", backend._user_principals)

    def test_set_principal_idempotent(self):
        """Test that calling set_principal twice is idempotent."""
        backend = MultiUserFilesystemBackend(self.test_dir)

        backend.set_principal("henry")
        resource1 = backend.get_resource("/henry/")

        backend.set_principal("henry")
        resource2 = backend.get_resource("/henry/")

        self.assertIsNotNone(resource1)
        self.assertIsNotNone(resource2)

    def test_set_principal_multiple_users(self):
        """Test creating multiple users."""
        backend = MultiUserFilesystemBackend(self.test_dir)

        users = ["alice", "bob", "charlie", "dave", "eve"]
        for user in users:
            backend.set_principal(user)

        for user in users:
            resource = backend.get_resource(f"/{user}/")
            self.assertIsNotNone(resource)
            self.assertIn(f"/{user}", backend._user_principals)

    def test_set_principal_creates_defaults(self):
        """Test that set_principal creates default calendar and addressbook."""
        backend = MultiUserFilesystemBackend(self.test_dir, create_defaults=True)
        backend.set_principal("ivan")

        # Check calendar was created
        calendar = backend.get_resource("/ivan/calendars/calendar/")
        self.assertIsNotNone(calendar)
        self.assertEqual(calendar.store.get_type(), STORE_TYPE_CALENDAR)

        # Check addressbook was created
        addressbook = backend.get_resource("/ivan/contacts/addressbook/")
        self.assertIsNotNone(addressbook)
        self.assertEqual(addressbook.store.get_type(), STORE_TYPE_ADDRESSBOOK)

        # Check inbox was created
        inbox = backend.get_resource("/ivan/inbox/")
        self.assertIsNotNone(inbox)
        self.assertEqual(inbox.store.get_type(), STORE_TYPE_SCHEDULE_INBOX)

    def test_set_principal_with_special_characters(self):
        """Test usernames with special characters."""
        backend = MultiUserFilesystemBackend(self.test_dir)

        # Test with underscores
        backend.set_principal("john_doe")
        self.assertIsNotNone(backend.get_resource("/john_doe/"))

        # Test with hyphens
        backend.set_principal("jane-doe")
        self.assertIsNotNone(backend.get_resource("/jane-doe/"))

        # Test with dots
        backend.set_principal("user.name")
        self.assertIsNotNone(backend.get_resource("/user.name/"))

    def test_set_principal_case_sensitive(self):
        """Test that usernames are case-sensitive."""
        backend = MultiUserFilesystemBackend(self.test_dir)

        backend.set_principal("Alice")
        backend.set_principal("alice")

        # Both should exist as separate principals
        self.assertIn("/Alice", backend._user_principals)
        self.assertIn("/alice", backend._user_principals)

    def test_find_principals_empty(self):
        """Test find_principals returns empty set initially."""
        backend = MultiUserFilesystemBackend(self.test_dir)
        self.assertEqual(backend.find_principals(), set())

    def test_find_principals_after_set(self):
        """Test find_principals returns created principals."""
        backend = MultiUserFilesystemBackend(self.test_dir)

        backend.set_principal("user1")
        backend.set_principal("user2")

        principals = backend.find_principals()
        self.assertIn("/user1", principals)
        self.assertIn("/user2", principals)

    def test_inherits_from_xandikos_backend(self):
        """Test that MultiUserFilesystemBackend has XandikosBackend methods."""
        backend = MultiUserFilesystemBackend(self.test_dir)

        # Should have methods from XandikosBackend
        self.assertTrue(hasattr(backend, "get_resource"))
        self.assertTrue(hasattr(backend, "create_collection"))
        self.assertTrue(hasattr(backend, "create_principal"))
        self.assertTrue(hasattr(backend, "_mark_as_principal"))

    def test_create_collection_after_principal(self):
        """Test creating additional collections after principal setup."""
        backend = MultiUserFilesystemBackend(self.test_dir)
        backend.set_principal("kate")

        # Create an additional calendar
        collection = backend.create_collection("/kate/calendars/work/")
        self.assertIsNotNone(collection)

    def test_empty_username_rejected(self):
        """Test that empty usernames are rejected for security."""
        backend = MultiUserFilesystemBackend(self.test_dir)
        with self.assertRaises(InvalidUsernameError):
            backend.set_principal("")


class AddParserTests(unittest.TestCase):
    """Tests for add_parser function."""

    def test_add_parser_creates_arguments(self):
        """Test that add_parser adds expected arguments."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        # Parse with required arguments
        args = parser.parse_args(["-d", "/tmp/test"])

        self.assertEqual(args.directory, "/tmp/test")
        self.assertEqual(args.principal_path_prefix, "/")
        self.assertEqual(args.principal_path_suffix, "/")
        self.assertEqual(args.listen_address, "localhost")
        self.assertEqual(args.port, 8080)
        self.assertFalse(args.dump_dav_xml)
        self.assertFalse(args.avahi)
        self.assertTrue(args.strict)
        self.assertFalse(args.debug)

    def test_add_parser_directory_required(self):
        """Test that directory argument is required."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            parser.parse_args([])

    def test_add_parser_custom_principal_paths(self):
        """Test parsing custom principal path arguments."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(
            [
                "-d",
                "/tmp/test",
                "--principal-path-prefix",
                "/users/",
                "--principal-path-suffix",
                "/dav/",
            ]
        )

        self.assertEqual(args.principal_path_prefix, "/users/")
        self.assertEqual(args.principal_path_suffix, "/dav/")

    def test_add_parser_listen_options(self):
        """Test parsing listen address and port."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(
            [
                "-d",
                "/tmp/test",
                "-l",
                "0.0.0.0",
                "-p",
                "9090",
            ]
        )

        self.assertEqual(args.listen_address, "0.0.0.0")
        self.assertEqual(args.port, 9090)

    def test_add_parser_long_listen_options(self):
        """Test parsing long-form listen options."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(
            [
                "--directory",
                "/tmp/test",
                "--listen-address",
                "127.0.0.1",
                "--port",
                "8888",
            ]
        )

        self.assertEqual(args.directory, "/tmp/test")
        self.assertEqual(args.listen_address, "127.0.0.1")
        self.assertEqual(args.port, 8888)

    def test_add_parser_socket_options(self):
        """Test parsing unix socket options."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(
            [
                "-d",
                "/tmp/test",
                "--socket-mode",
                "660",
                "--socket-group",
                "www-data",
            ]
        )

        self.assertEqual(args.socket_mode, "660")
        self.assertEqual(args.socket_group, "www-data")

    def test_add_parser_route_prefix(self):
        """Test parsing route prefix."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(
            [
                "-d",
                "/tmp/test",
                "--route-prefix",
                "/caldav/",
            ]
        )

        self.assertEqual(args.route_prefix, "/caldav/")

    def test_add_parser_metrics_port(self):
        """Test parsing metrics port."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(
            [
                "-d",
                "/tmp/test",
                "--metrics-port",
                "9100",
            ]
        )

        self.assertEqual(args.metrics_port, "9100")

    def test_add_parser_debug_flag(self):
        """Test parsing debug flag."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(["-d", "/tmp/test", "--debug"])
        self.assertTrue(args.debug)

    def test_add_parser_dump_dav_xml_flag(self):
        """Test parsing dump-dav-xml flag."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(["-d", "/tmp/test", "--dump-dav-xml"])
        self.assertTrue(args.dump_dav_xml)

    def test_add_parser_avahi_flag(self):
        """Test parsing avahi flag."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(["-d", "/tmp/test", "--avahi"])
        self.assertTrue(args.avahi)

    def test_add_parser_no_strict_flag(self):
        """Test parsing no-strict flag."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(["-d", "/tmp/test", "--no-strict"])
        self.assertFalse(args.strict)

    def test_add_parser_no_detect_systemd_flag(self):
        """Test parsing no-detect-systemd flag."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(["-d", "/tmp/test", "--no-detect-systemd"])
        self.assertFalse(args.detect_systemd)

    def test_add_parser_hidden_paranoid(self):
        """Test parsing hidden paranoid argument."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(["-d", "/tmp/test", "--paranoid"])
        self.assertTrue(args.paranoid)

    def test_add_parser_hidden_index_threshold(self):
        """Test parsing hidden index-threshold argument."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(["-d", "/tmp/test", "--index-threshold", "500"])
        self.assertEqual(args.index_threshold, 500)

    def test_add_parser_unix_socket_path(self):
        """Test parsing unix socket as listen address."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        args = parser.parse_args(
            [
                "-d",
                "/tmp/test",
                "-l",
                "/run/xandikos/web.sock",
            ]
        )

        self.assertEqual(args.listen_address, "/run/xandikos/web.sock")

    def test_add_parser_hide_principals_flag(self):
        """Test parsing hide-principals flag."""
        parser = argparse.ArgumentParser()
        add_parser(parser)

        # Default is False (show principals)
        args = parser.parse_args(["-d", "/tmp/test"])
        self.assertFalse(args.hide_principals)

        # With flag, hide principals
        args = parser.parse_args(["-d", "/tmp/test", "--hide-principals"])
        self.assertTrue(args.hide_principals)


class MultiUserIntegrationTests(unittest.TestCase):
    """Integration tests for multi-user functionality."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_user_isolation(self):
        """Test that users have isolated data spaces."""
        backend = MultiUserFilesystemBackend(self.test_dir)

        backend.set_principal("user1")
        backend.set_principal("user2")

        # Each user should have their own calendar home
        user1_calendars = backend.get_resource("/user1/calendars/")
        user2_calendars = backend.get_resource("/user2/calendars/")

        self.assertIsNotNone(user1_calendars)
        self.assertIsNotNone(user2_calendars)

        # Verify they are different resources
        self.assertNotEqual(
            backend._map_to_file_path("/user1/calendars/"),
            backend._map_to_file_path("/user2/calendars/"),
        )

    def test_user_directory_structure(self):
        """Test that correct directory structure is created."""
        backend = MultiUserFilesystemBackend(self.test_dir)
        backend.set_principal("testuser")

        # Check directory structure exists on disk
        user_path = os.path.join(self.test_dir, "testuser")
        self.assertTrue(os.path.isdir(user_path))

        calendars_path = os.path.join(user_path, "calendars")
        self.assertTrue(os.path.isdir(calendars_path))

        contacts_path = os.path.join(user_path, "contacts")
        self.assertTrue(os.path.isdir(contacts_path))

    def test_nested_principal_paths(self):
        """Test principals with deeply nested paths."""
        backend = MultiUserFilesystemBackend(
            self.test_dir,
            principal_path_prefix="/org/company/users/",
            principal_path_suffix="/profile/",
        )
        backend.set_principal("employee")

        resource = backend.get_resource("/org/company/users/employee/profile/")
        self.assertIsNotNone(resource)

        # Check file system path
        expected_path = os.path.join(
            self.test_dir, "org", "company", "users", "employee", "profile"
        )
        self.assertTrue(os.path.isdir(expected_path))

    def test_concurrent_user_creation(self):
        """Test creating many users."""
        backend = MultiUserFilesystemBackend(self.test_dir)

        # Create many users
        for i in range(50):
            backend.set_principal(f"user{i}")

        # Verify all were created
        for i in range(50):
            resource = backend.get_resource(f"/user{i}/")
            self.assertIsNotNone(resource)

        self.assertEqual(len(backend.find_principals()), 50)

    def test_principal_with_numeric_name(self):
        """Test principal with numeric username."""
        backend = MultiUserFilesystemBackend(self.test_dir)
        backend.set_principal("12345")

        resource = backend.get_resource("/12345/")
        self.assertIsNotNone(resource)

    def test_principal_calendar_operations(self):
        """Test basic calendar operations after principal creation."""
        backend = MultiUserFilesystemBackend(self.test_dir, create_defaults=True)
        backend.set_principal("caluser")

        calendar = backend.get_resource("/caluser/calendars/calendar/")
        self.assertIsNotNone(calendar)

        # Test setting calendar properties
        calendar.store.set_description("Test Calendar")
        self.assertEqual(calendar.store.get_description(), "Test Calendar")

        calendar.store.set_color("#FF0000")
        self.assertEqual(calendar.store.get_color(), "#FF0000")

    def test_principal_addressbook_operations(self):
        """Test basic addressbook operations after principal creation."""
        backend = MultiUserFilesystemBackend(self.test_dir, create_defaults=True)
        backend.set_principal("addruser")

        addressbook = backend.get_resource("/addruser/contacts/addressbook/")
        self.assertIsNotNone(addressbook)

        # Test setting addressbook properties
        addressbook.store.set_description("Test Addressbook")
        self.assertEqual(addressbook.store.get_description(), "Test Addressbook")


class UserAccessControlTests(unittest.TestCase):
    """Tests for user access control and isolation."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_current_user_principal_substitution(self):
        """Test that current_user_principal uses REMOTE_USER substitution."""
        from xandikos.web import XandikosApp

        backend = MultiUserFilesystemBackend(self.test_dir)
        backend.set_principal("alice")

        # Create app with template for current_user_principal
        app = XandikosApp(
            backend,
            current_user_principal="/%(REMOTE_USER)s/",
        )

        # The app should be configured with the template
        self.assertIsNotNone(app)

    def test_users_have_separate_calendar_homes(self):
        """Test that each user has a separate calendar home path."""
        backend = MultiUserFilesystemBackend(self.test_dir, create_defaults=True)

        backend.set_principal("alice")
        backend.set_principal("bob")

        alice_calendar = backend.get_resource("/alice/calendars/calendar/")
        bob_calendar = backend.get_resource("/bob/calendars/calendar/")

        self.assertIsNotNone(alice_calendar)
        self.assertIsNotNone(bob_calendar)

        # Verify they have different file paths
        self.assertNotEqual(
            alice_calendar.store.path,
            bob_calendar.store.path,
        )

    def test_users_have_separate_addressbook_homes(self):
        """Test that each user has a separate addressbook home path."""
        backend = MultiUserFilesystemBackend(self.test_dir, create_defaults=True)

        backend.set_principal("alice")
        backend.set_principal("bob")

        alice_addressbook = backend.get_resource("/alice/contacts/addressbook/")
        bob_addressbook = backend.get_resource("/bob/contacts/addressbook/")

        self.assertIsNotNone(alice_addressbook)
        self.assertIsNotNone(bob_addressbook)

        # Verify they have different file paths
        self.assertNotEqual(
            alice_addressbook.store.path,
            bob_addressbook.store.path,
        )

    def test_user_data_stored_in_separate_directories(self):
        """Test that user data is stored in physically separate directories."""
        backend = MultiUserFilesystemBackend(self.test_dir)

        backend.set_principal("alice")
        backend.set_principal("bob")

        alice_path = os.path.join(self.test_dir, "alice")
        bob_path = os.path.join(self.test_dir, "bob")

        self.assertTrue(os.path.isdir(alice_path))
        self.assertTrue(os.path.isdir(bob_path))

        # Verify no overlap in paths
        self.assertFalse(alice_path.startswith(bob_path))
        self.assertFalse(bob_path.startswith(alice_path))

    def test_backend_can_access_any_user_resource(self):
        """Test that backend access is not restricted by user.

        NOTE: This documents current behavior - the backend does not
        enforce access control. This is intentional as access control
        is expected to be handled by a reverse proxy.
        """
        backend = MultiUserFilesystemBackend(self.test_dir, create_defaults=True)

        backend.set_principal("alice")
        backend.set_principal("bob")

        # Backend can access both users' resources
        alice_calendar = backend.get_resource("/alice/calendars/calendar/")
        bob_calendar = backend.get_resource("/bob/calendars/calendar/")

        self.assertIsNotNone(alice_calendar)
        self.assertIsNotNone(bob_calendar)

    def test_principal_path_determines_user_home(self):
        """Test that principal path correctly determines user's home location."""
        backend = MultiUserFilesystemBackend(
            self.test_dir,
            principal_path_prefix="/users/",
            principal_path_suffix="/",
        )

        backend.set_principal("alice")

        # Alice's resources should be under /users/alice/
        alice_principal = backend.get_resource("/users/alice/")
        alice_calendars = backend.get_resource("/users/alice/calendars/")

        self.assertIsNotNone(alice_principal)
        self.assertIsNotNone(alice_calendars)

        # Root should not contain alice directly
        root = backend.get_resource("/")
        self.assertIsNotNone(root)

    def test_find_principals_returns_all_users(self):
        """Test that find_principals returns all registered users."""
        backend = MultiUserFilesystemBackend(self.test_dir)

        backend.set_principal("alice")
        backend.set_principal("bob")
        backend.set_principal("charlie")

        principals = backend.find_principals()

        self.assertEqual(len(principals), 3)
        self.assertIn("/alice", principals)
        self.assertIn("/bob", principals)
        self.assertIn("/charlie", principals)

    def test_each_user_gets_own_inbox(self):
        """Test that each user has their own schedule inbox."""
        backend = MultiUserFilesystemBackend(self.test_dir, create_defaults=True)

        backend.set_principal("alice")
        backend.set_principal("bob")

        alice_inbox = backend.get_resource("/alice/inbox/")
        bob_inbox = backend.get_resource("/bob/inbox/")

        self.assertIsNotNone(alice_inbox)
        self.assertIsNotNone(bob_inbox)

        # Verify they have different file paths
        self.assertNotEqual(
            alice_inbox.store.path,
            bob_inbox.store.path,
        )


class MultiUserXandikosAppAuthorizationTests(unittest.TestCase):
    """Tests for MultiUserXandikosApp path-based authorization."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.backend = MultiUserFilesystemBackend(self.test_dir)
        self.backend.set_principal("alice")
        self.backend.set_principal("bob")
        self.app = MultiUserXandikosApp(
            self.backend,
            current_user_principal="/%(REMOTE_USER)s/",
        )

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_user_can_access_own_principal(self):
        """Test that a user can access their own principal path."""
        environ = {"REMOTE_USER": "alice"}
        # Should not raise
        self.app.check_access(environ, "/alice/", "GET")
        self.app.check_access(environ, "/alice", "GET")

    def test_user_can_access_own_calendar(self):
        """Test that a user can access their own calendar."""
        environ = {"REMOTE_USER": "alice"}
        # Should not raise
        self.app.check_access(environ, "/alice/calendars/", "GET")
        self.app.check_access(environ, "/alice/calendars/calendar/", "GET")

    def test_user_can_access_own_addressbook(self):
        """Test that a user can access their own addressbook."""
        environ = {"REMOTE_USER": "alice"}
        # Should not raise
        self.app.check_access(environ, "/alice/contacts/", "GET")
        self.app.check_access(environ, "/alice/contacts/addressbook/", "GET")

    def test_user_cannot_access_other_user_principal(self):
        """Test that a user cannot access another user's principal."""
        environ = {"REMOTE_USER": "alice"}
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/bob/", "GET")

    def test_user_cannot_access_other_user_calendar(self):
        """Test that a user cannot access another user's calendar."""
        environ = {"REMOTE_USER": "alice"}
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/bob/calendars/", "GET")
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/bob/calendars/calendar/", "GET")

    def test_user_cannot_access_other_user_addressbook(self):
        """Test that a user cannot access another user's addressbook."""
        environ = {"REMOTE_USER": "alice"}
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/bob/contacts/", "GET")
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/bob/contacts/addressbook/", "GET")

    def test_user_can_access_root(self):
        """Test that users can access the root path for discovery."""
        environ = {"REMOTE_USER": "alice"}
        # Should not raise
        self.app.check_access(environ, "/", "GET")

    def test_user_can_access_wellknown_caldav(self):
        """Test that users can access .well-known/caldav."""
        environ = {"REMOTE_USER": "alice"}
        # Should not raise
        self.app.check_access(environ, "/.well-known/caldav", "GET")

    def test_user_can_access_wellknown_carddav(self):
        """Test that users can access .well-known/carddav."""
        environ = {"REMOTE_USER": "alice"}
        # Should not raise
        self.app.check_access(environ, "/.well-known/carddav", "GET")

    def test_unauthenticated_user_denied_by_default(self):
        """Test that unauthenticated requests are denied by default.

        Multi-user mode requires authentication to access user resources.
        Only root and well-known paths are accessible without authentication.
        """
        environ = {}  # No REMOTE_USER
        # Should raise ForbiddenError for user paths
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/alice/calendars/", "GET")
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/bob/calendars/", "GET")

    def test_authorization_applies_to_all_methods(self):
        """Test that authorization applies to various HTTP methods."""
        environ = {"REMOTE_USER": "alice"}

        # Alice can use various methods on her own resources
        for method in ["GET", "PUT", "DELETE", "PROPFIND", "PROPPATCH", "MKCOL"]:
            self.app.check_access(environ, "/alice/calendars/", method)

        # Alice cannot use any method on Bob's resources
        for method in ["GET", "PUT", "DELETE", "PROPFIND", "PROPPATCH", "MKCOL"]:
            with self.assertRaises(ForbiddenError):
                self.app.check_access(environ, "/bob/calendars/", method)

    def test_forbidden_error_message_is_generic(self):
        """Test that ForbiddenError uses generic message to avoid info disclosure."""
        environ = {"REMOTE_USER": "alice"}
        try:
            self.app.check_access(environ, "/bob/calendars/", "GET")
            self.fail("Expected ForbiddenError")
        except ForbiddenError as e:
            # Should be generic message without username or path details
            self.assertEqual(e.message, "Access denied")
            # Should NOT contain sensitive details
            self.assertNotIn("alice", e.message)
            self.assertNotIn("/bob/calendars/", e.message)

    def test_path_normalization(self):
        """Test that paths are normalized correctly."""
        environ = {"REMOTE_USER": "alice"}

        # Various path formats should work for Alice
        self.app.check_access(environ, "/alice", "GET")
        self.app.check_access(environ, "/alice/", "GET")
        self.app.check_access(environ, "alice/", "GET")  # Without leading slash

        # Various path formats should be denied for Bob
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/bob", "GET")
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/bob/", "GET")

    def test_dotdot_traversal_is_denied(self):
        """`..` segments must not defeat the principal prefix check."""
        environ = {"REMOTE_USER": "alice"}
        with self.assertRaises(ForbiddenError):
            self.app.check_access(
                environ, "/alice/../bob/calendars/calendar/x.ics", "GET"
            )
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/alice/../bob/", "PUT")
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/alice/../bob", "DELETE")


class MultiUserXandikosAppCustomPrefixTests(unittest.TestCase):
    """Tests for MultiUserXandikosApp with custom principal path prefix/suffix."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.backend = MultiUserFilesystemBackend(
            self.test_dir,
            principal_path_prefix="/users/",
            principal_path_suffix="/home/",
        )
        self.backend.set_principal("alice")
        self.backend.set_principal("bob")
        self.app = MultiUserXandikosApp(
            self.backend,
            current_user_principal="/users/%(REMOTE_USER)s/home/",
        )

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_user_can_access_own_path_with_custom_prefix(self):
        """Test access with custom principal path prefix."""
        environ = {"REMOTE_USER": "alice"}
        # Should not raise
        self.app.check_access(environ, "/users/alice/home/", "GET")
        self.app.check_access(environ, "/users/alice/home/calendars/", "GET")

    def test_user_cannot_access_other_path_with_custom_prefix(self):
        """Test denial with custom principal path prefix."""
        environ = {"REMOTE_USER": "alice"}
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/users/bob/home/", "GET")
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/users/bob/home/calendars/", "GET")

    def test_user_cannot_access_partial_match(self):
        """Test that partial path matches don't grant access."""
        environ = {"REMOTE_USER": "alice"}
        # /users/alice/ without /home/ suffix should be denied
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/users/alice/", "GET")
        # /alice/ without /users/ prefix should be denied
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/alice/home/", "GET")

    def test_root_still_accessible(self):
        """Test that root is still accessible with custom prefix."""
        environ = {"REMOTE_USER": "alice"}
        self.app.check_access(environ, "/", "GET")


class UsernameValidationTests(unittest.TestCase):
    """Tests for username validation security."""

    def test_valid_username(self):
        """Test that valid usernames are accepted."""
        # Should not raise
        validate_username("alice")
        validate_username("bob123")
        validate_username("user-name")
        validate_username("user_name")
        validate_username("user.name")
        validate_username("UPPERCASE")

    def test_empty_username_rejected(self):
        """Test that empty usernames are rejected."""
        with self.assertRaises(InvalidUsernameError):
            validate_username("")

    def test_slash_in_username_rejected(self):
        """Test that usernames with slashes are rejected."""
        with self.assertRaises(InvalidUsernameError):
            validate_username("user/name")
        with self.assertRaises(InvalidUsernameError):
            validate_username("/alice")
        with self.assertRaises(InvalidUsernameError):
            validate_username("alice/")

    def test_backslash_in_username_rejected(self):
        """Test that usernames with backslashes are rejected."""
        with self.assertRaises(InvalidUsernameError):
            validate_username("user\\name")

    def test_dotdot_in_username_rejected(self):
        """Test that usernames with '..' are rejected."""
        with self.assertRaises(InvalidUsernameError):
            validate_username("..")
        with self.assertRaises(InvalidUsernameError):
            validate_username("..bob")
        with self.assertRaises(InvalidUsernameError):
            validate_username("bob..")
        with self.assertRaises(InvalidUsernameError):
            validate_username("a..b")

    def test_null_byte_in_username_rejected(self):
        """Test that usernames with null bytes are rejected."""
        with self.assertRaises(InvalidUsernameError):
            validate_username("user\x00name")

    def test_long_username_rejected(self):
        """Test that extremely long usernames are rejected."""
        with self.assertRaises(InvalidUsernameError):
            validate_username("a" * 256)

    def test_dot_username_rejected(self):
        """Test that '.' username is rejected."""
        with self.assertRaises(InvalidUsernameError):
            validate_username(".")

    def test_max_length_username_accepted(self):
        """Test that max length usernames are accepted."""
        # Should not raise
        validate_username("a" * 255)


class SecurityTests(unittest.TestCase):
    """Security-focused tests for multi-user mode."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.backend = MultiUserFilesystemBackend(self.test_dir)
        self.backend.set_principal("alice")
        self.backend.set_principal("bob")
        self.app = MultiUserXandikosApp(
            self.backend,
            current_user_principal="/%(REMOTE_USER)s/",
            require_auth=True,
        )

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_unauthenticated_access_to_user_data_denied(self):
        """Test that unauthenticated requests cannot access user data."""
        environ = {}  # No REMOTE_USER
        with self.assertRaises(ForbiddenError) as ctx:
            self.app.check_access(environ, "/alice/calendars/", "GET")
        # Message should be generic to avoid path disclosure
        self.assertEqual(ctx.exception.message, "Authentication required")

    def test_unauthenticated_can_access_root(self):
        """Test that unauthenticated requests can access root for discovery."""
        environ = {}  # No REMOTE_USER
        # Should not raise
        self.app.check_access(environ, "/", "GET")

    def test_unauthenticated_can_access_wellknown(self):
        """Test that unauthenticated requests can access well-known paths."""
        environ = {}  # No REMOTE_USER
        # Should not raise
        self.app.check_access(environ, "/.well-known/caldav", "GET")
        self.app.check_access(environ, "/.well-known/carddav", "GET")

    def test_path_traversal_username_rejected(self):
        """Test that path traversal attempts in username are rejected."""
        with self.assertRaises(InvalidUsernameError):
            self.backend.set_principal("../bob")
        with self.assertRaises(InvalidUsernameError):
            self.backend.set_principal("alice/../bob")
        with self.assertRaises(InvalidUsernameError):
            self.backend.set_principal("alice/../../etc/passwd")

    def test_require_auth_false_allows_unauthenticated(self):
        """Test that require_auth=False allows unauthenticated access."""
        app = MultiUserXandikosApp(
            self.backend,
            current_user_principal="/%(REMOTE_USER)s/",
            require_auth=False,
        )
        environ = {}  # No REMOTE_USER
        # Should not raise with require_auth=False
        app.check_access(environ, "/alice/calendars/", "GET")

    def test_cannot_access_other_user_via_move_destination(self):
        """Test that MOVE destination to other user's path is denied.

        This tests that the authorization is checked on destination paths,
        not just source paths.
        """
        environ = {"REMOTE_USER": "alice"}
        # Alice can access her own path
        self.app.check_access(environ, "/alice/calendars/event.ics", "MOVE")
        # But not Bob's path (even as destination)
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/bob/calendars/event.ics", "MOVE")

    def test_cannot_access_other_user_via_copy_destination(self):
        """Test that COPY destination to other user's path is denied."""
        environ = {"REMOTE_USER": "alice"}
        # Alice can access her own path
        self.app.check_access(environ, "/alice/calendars/event.ics", "COPY")
        # But not Bob's path (even as destination)
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/bob/calendars/event.ics", "COPY")

    def test_all_http_methods_authorized(self):
        """Test that authorization applies to all HTTP methods."""
        environ = {"REMOTE_USER": "alice"}
        methods = [
            "GET",
            "PUT",
            "DELETE",
            "POST",
            "PROPFIND",
            "PROPPATCH",
            "MKCOL",
            "MKCALENDAR",
            "MOVE",
            "COPY",
            "REPORT",
            "OPTIONS",
        ]
        for method in methods:
            # Alice can use any method on her resources
            self.app.check_access(environ, "/alice/calendars/", method)
            # But not on Bob's
            with self.assertRaises(ForbiddenError):
                self.app.check_access(environ, "/bob/calendars/", method)


class DestinationAuthorizationTests(unittest.TestCase):
    """MOVE and COPY must not write outside the user's own principal."""

    def setUp(self):
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.test_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.test_dir)
        self.backend = MultiUserFilesystemBackend(self.test_dir, create_defaults=True)
        self.app = MultiUserXandikosApp(
            self.backend,
            current_user_principal="/%(REMOTE_USER)s/",
            require_auth=True,
        )
        self.assertEqual(
            "201 Created",
            self._request("alice", "PUT", ALICE_EVENT_PATH, body=_event("alice"))[0],
        )
        self.assertEqual(
            "201 Created",
            self._request("bob", "PUT", BOB_EVENT_PATH, body=_event("bob"))[0],
        )
        code, self.bob_event = self._request("bob", "GET", BOB_EVENT_PATH)
        self.assertEqual("200 OK", code)

    def _request(self, user, method, path, body=b"", destination=None):
        environ = {
            "PATH_INFO": path,
            "REQUEST_METHOD": method,
            "REMOTE_USER": user,
            "CONTENT_TYPE": "text/calendar",
            "CONTENT_LENGTH": str(len(body)),
            "wsgi.input": io.BytesIO(body),
        }
        if destination is not None:
            environ["HTTP_DESTINATION"] = destination
        setup_testing_defaults(environ)
        environ["HTTP_HOST"] = "localhost"
        codes = []

        def start_response(code, headers):
            codes.append(code)

        contents = b"".join(self.app(environ, start_response))
        return codes[0], contents

    def _assert_bob_untouched(self):
        code, contents = self._request("bob", "GET", BOB_EVENT_PATH)
        self.assertEqual("200 OK", code)
        self.assertEqual(self.bob_event, contents)

    def test_copy_collection_within_own_principal(self):
        code, _ = self._request(
            "alice",
            "COPY",
            "/alice/calendars/calendar/",
            destination="http://localhost/alice/calendars/my%20copy/",
        )
        self.assertEqual("201 Created", code)
        self.assertIsNotNone(self.backend.get_resource("/alice/calendars/my copy"))

    def test_copy_to_other_user(self):
        code, _ = self._request(
            "alice",
            "COPY",
            ALICE_EVENT_PATH,
            destination=f"http://localhost{BOB_EVENT_PATH}",
        )
        self.assertEqual("403 Forbidden", code)
        self._assert_bob_untouched()

    def test_copy_to_other_user_via_encoded_dotdot(self):
        code, _ = self._request(
            "alice",
            "COPY",
            ALICE_EVENT_PATH,
            destination=f"http://localhost/alice/%2e%2e{BOB_EVENT_PATH}",
        )
        self.assertEqual("403 Forbidden", code)
        self._assert_bob_untouched()

    def test_move_to_other_user_via_encoded_dotdot(self):
        code, _ = self._request(
            "alice",
            "MOVE",
            ALICE_EVENT_PATH,
            destination=f"http://localhost/alice/%2e%2e{BOB_EVENT_PATH}",
        )
        self.assertEqual("403 Forbidden", code)
        self._assert_bob_untouched()

    def test_copy_to_other_user_via_encoded_slash(self):
        code, _ = self._request(
            "alice",
            "COPY",
            ALICE_EVENT_PATH,
            destination=(
                "http://localhost/alice/calendars/calendar/"
                "..%2f..%2f..%2fbob%2fcalendars%2fcalendar%2fevent.ics"
            ),
        )
        self.assertEqual("403 Forbidden", code)
        self._assert_bob_untouched()

    def test_copy_collection_to_other_user_via_encoded_dotdot(self):
        code, _ = self._request(
            "alice",
            "COPY",
            "/alice/calendars/calendar/",
            destination="http://localhost/alice/%2e%2e/bob/calendars/stolen/",
        )
        self.assertEqual("403 Forbidden", code)
        self.assertIsNone(self.backend.get_resource("/bob/calendars/stolen"))


class PropfindAuthorizationTests(unittest.TestCase):
    """Tests for PROPFIND authorization filtering with depth > 0."""

    def setUp(self):
        self.test_dir = tempfile.mkdtemp()
        self.backend = MultiUserFilesystemBackend(self.test_dir, create_defaults=True)
        self.backend.set_principal("alice")
        self.backend.set_principal("bob")
        self.app = MultiUserXandikosApp(
            self.backend,
            current_user_principal="/%(REMOTE_USER)s/",
            require_auth=True,
        )

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_propfind_on_root_only_shows_own_principal(self):
        """Test that PROPFIND on root with depth only shows user's own principal.

        This is a critical security test - PROPFIND with Depth > 0 on root
        should only return resources the user is authorized to see, not
        other users' resources.
        """
        # Create environ for alice
        environ = {"REMOTE_USER": "alice", "SCRIPT_NAME": ""}

        # Test the check_access callback mechanism used by traverse_resource
        # Alice should be able to access her own paths
        self.app.check_access(environ, "/alice/", "PROPFIND")
        self.app.check_access(environ, "/alice/calendars/", "PROPFIND")

        # Alice should NOT be able to access Bob's paths
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/bob/", "PROPFIND")
        with self.assertRaises(ForbiddenError):
            self.app.check_access(environ, "/bob/calendars/", "PROPFIND")

    def test_propfind_depth_filtering_callback(self):
        """Test the filtering callback pattern used by PropfindMethod."""
        from xandikos.webdav import ForbiddenError, href_to_path

        environ = {"REMOTE_USER": "alice", "SCRIPT_NAME": ""}

        def check_resource_access(href: str) -> bool:
            """Simulate the check used in PropfindMethod."""
            path = href_to_path(environ, href)
            if path is None:
                return False
            try:
                self.app.check_access(environ, path, "PROPFIND")
                return True
            except ForbiddenError:
                return False

        # Alice's paths should pass
        self.assertTrue(check_resource_access("/alice/"))
        self.assertTrue(check_resource_access("/alice/calendars/"))
        self.assertTrue(check_resource_access("/alice/contacts/"))

        # Bob's paths should fail
        self.assertFalse(check_resource_access("/bob/"))
        self.assertFalse(check_resource_access("/bob/calendars/"))
        self.assertFalse(check_resource_access("/bob/contacts/"))

        # Root should pass (allowed for discovery)
        self.assertTrue(check_resource_access("/"))

    def test_traverse_resource_with_authorization(self):
        """Test traverse_resource with authorization filtering.

        This test verifies that traverse_resource correctly filters out
        resources that the user is not authorized to access, using Alice's
        calendar collection as the base resource.
        """
        import asyncio
        from xandikos.webdav import traverse_resource

        # Get alice's calendar collection (which is a real Collection)
        alice_calendars = self.backend.get_resource("/alice/calendars/")
        self.assertIsNotNone(alice_calendars)

        environ = {"REMOTE_USER": "alice", "SCRIPT_NAME": ""}

        def check_access(href: str) -> bool:
            """Authorization callback for traverse_resource."""
            path = href.rstrip("/") or "/"
            if not path.startswith("/"):
                path = "/" + path
            try:
                self.app.check_access(environ, path, "PROPFIND")
                return True
            except ForbiddenError:
                return False

        async def collect_traversed():
            results = []
            async for href, resource in traverse_resource(
                alice_calendars, "/alice/calendars/", "1", check_access=check_access
            ):
                results.append(href)
            return results

        traversed = asyncio.run(collect_traversed())

        # Should include alice's calendars collection
        self.assertIn("/alice/calendars/", traversed)

        # Should include alice's default calendar
        self.assertIn("/alice/calendars/calendar/", traversed)

    def test_traverse_filters_unauthorized_children(self):
        """Test that traverse_resource skips unauthorized children.

        This simulates the scenario where a collection contains references
        to resources the user cannot access (e.g., if we had a shared
        calendar home with multiple users' calendars).
        """
        import asyncio
        from xandikos.webdav import traverse_resource, Collection

        # Create a mock collection that returns both alice and bob resources
        class MockCollection(Collection):
            resource_types = Collection.resource_types

            def members(self):
                # Simulate a collection that contains both users' resources
                alice_cal = self.backend.get_resource("/alice/calendars/calendar/")
                bob_cal = self.backend.get_resource("/bob/calendars/calendar/")
                # Note: in real code paths would be relative, but we use
                # absolute hrefs here for testing the authorization filter
                yield ("alice-calendar", alice_cal)
                yield ("bob-calendar", bob_cal)

            def __init__(self, backend):
                self.backend = backend

        mock_collection = MockCollection(self.backend)

        def check_access(href: str) -> bool:
            """Check if alice can access the path."""
            # For this test, alice can only access her own resources
            # The href will be like /shared/bob-calendar/ (with trailing slash for collections)
            if "bob-calendar" in href:
                return False
            return True

        async def collect_traversed():
            results = []
            async for href, resource in traverse_resource(
                mock_collection, "/shared/", "1", check_access=check_access
            ):
                results.append(href)
            return results

        traversed = asyncio.run(collect_traversed())

        # Should include the base collection
        self.assertIn("/shared/", traversed)

        # Should include alice's calendar (authorized) - collections get trailing slash
        self.assertIn("/shared/alice-calendar/", traversed)

        # Should NOT include bob's calendar (filtered out)
        self.assertNotIn("/shared/bob-calendar/", traversed)


class ModuleExportsTests(unittest.TestCase):
    """Tests for module exports and imports."""

    def test_module_exports(self):
        """Test that expected symbols are exported."""
        from xandikos import multi_user

        self.assertTrue(hasattr(multi_user, "MultiUserFilesystemBackend"))
        self.assertTrue(hasattr(multi_user, "MultiUserXandikosApp"))
        self.assertTrue(hasattr(multi_user, "InvalidUsernameError"))
        self.assertTrue(hasattr(multi_user, "validate_username"))
        self.assertTrue(hasattr(multi_user, "add_parser"))
        self.assertTrue(hasattr(multi_user, "main"))

    def test_all_exports(self):
        """Test __all__ contains expected exports."""
        from xandikos.multi_user import __all__

        self.assertIn("MultiUserFilesystemBackend", __all__)
        self.assertIn("MultiUserXandikosApp", __all__)
        self.assertIn("InvalidUsernameError", __all__)
        self.assertIn("validate_username", __all__)
        self.assertIn("add_parser", __all__)
        self.assertIn("main", __all__)

    def test_parser_accepts_defaults(self):
        """--defaults is accepted and defaults to off."""
        import argparse

        from xandikos.multi_user import add_parser

        parser = argparse.ArgumentParser()
        add_parser(parser)

        self.assertFalse(parser.parse_args(["-d", "/tmp"]).defaults)
        self.assertTrue(parser.parse_args(["-d", "/tmp", "--defaults"]).defaults)

    def test_multi_user_backend_importable(self):
        """Test that MultiUserFilesystemBackend can be imported directly."""
        from xandikos.multi_user import MultiUserFilesystemBackend

        self.assertIsNotNone(MultiUserFilesystemBackend)

    def test_add_parser_importable(self):
        """Test that add_parser can be imported directly."""
        from xandikos.multi_user import add_parser

        self.assertIsNotNone(add_parser)
        self.assertTrue(callable(add_parser))

    def test_main_importable(self):
        """Test that main can be imported directly."""
        from xandikos.multi_user import main

        self.assertIsNotNone(main)
        self.assertTrue(callable(main))
