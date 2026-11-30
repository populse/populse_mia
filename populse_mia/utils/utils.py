"""
Module that contains multiple functions used across Mia.
"""

##########################################################################
# Populse_mia - Copyright (C) IRMaGe/CEA, 2018
# Distributed under the terms of the CeCILL license, as published by
# the CEA-CNRS-INRIA. Refer to the LICENSE file or to
# http://www.cecill.info/licences/Licence_CeCILL_V2.1-en.html
# for details.
##########################################################################

import ast
import atexit
import datetime
import inspect
import logging
import os
import pkgutil
import re
import signal
import subprocess
import sys
import traceback
import types
import typing
from functools import partial
from pathlib import Path
from typing import get_args, get_origin

import argon2
import dateutil.parser
import yaml

# Capsul imports
from capsul.api import (  # noqa E402
    Node,
    Pipeline,
    Process,
    ProcessNode,
    get_process_instance,
)
from packaging import version

# PyQt5 imports
from PyQt5.QtCore import QDate, QDateTime, QDir, QLockFile, Qt, QTime, QVariant
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)
from soma.controller.trait_utils import is_file_trait

# Soma-base imports
from soma.qt_gui.qtThread import QtThreadCall  # noqa E402
from traits.api import Undefined

# Populse_mia imports
from populse_mia.data_manager import (  # noqa E402
    COLLECTION_CURRENT,
    COLLECTION_INITIAL,
    FIELD_TYPE_BOOLEAN,
    FIELD_TYPE_DATE,
    FIELD_TYPE_DATETIME,
    FIELD_TYPE_FLOAT,
    FIELD_TYPE_INTEGER,
    FIELD_TYPE_JSON,
    FIELD_TYPE_STRING,
    FIELD_TYPE_TIME,
)

__all__ = [
    "PackagesInstall",
    "_is_valid_date",
    "check_python_version",
    "check_value_type",
    "dict4runtime_update",
    "get_db_field_value",
    "get_document_names",
    "get_field_names",
    "get_shown_tags",
    "get_value",
    "launch_mia",
    "message_already_exists",
    "remove_document",
    "safe_connect",
    "safe_disconnect",
    "set_db_field_value",
    "set_filters_directory_as_default",
    "set_item_data",
    "set_projects_directory_as_default",
    "table_to_database",
    "type_name",
    "update_auto_inheritance",
    "verCmp",
    "verify_processes",
    "verify_setup",
]

logger = logging.getLogger(__name__)

default_password = "admin1234"
ph = argon2.PasswordHasher()


class PackagesInstall:
    """
    Helps make a pipeline package available in the Mia pipeline library
    recursively.

    Contains:

        Methods:

            - add_package: provide recursive representation of a package
    """

    # These classes should not appear in available processes
    _already_loaded = {
        "populse_mia.user_interface.pipeline_manager.process_mia.ProcessMIA",
        "capsul.process.process.Process",
        "capsul.process.process.NipypeProcess",
        "capsul.process.process.FileCopyProcess",
        "capsul.pipeline.pipeline_nodes.ProcessNode",
        "capsul.pipeline.pipeline_nodes.PipelineNode",
        "capsul.pipeline.pipeline_nodes.Node",
    }

    def __init__(self):
        """Initializes the package registry."""
        self.packages = {}

    def add_package(self, module_name, class_name=None):
        """
        Recursively adds a package and its subpackages/modules to the Mia
        pipeline library.

        :param module_name: Name of the module to add to the pipeline library.
        :type module_name: str
        :param class_name: Specific class to add (optional). Only this pipeline
            will be added to the pipeline library.
        :type class_name: str

        :return: Dictionary of dictionaries containing
            package/subpackages/pipelines status.
            ex: {package: {subpackage: {pipeline: 'process_enabled'}}}
        :rtype: dict
        """

        # (filter out test modules)
        if (
            module_name
            and "test" not in module_name.split(".")
            and "tests" not in module_name.split(".")
        ):
            # reloading the package
            sys.modules.pop(module_name, None)

            try:
                __import__(module_name)
                pkg = sys.modules[module_name]

                for k, v in sorted(pkg.__dict__.items()):

                    if class_name and k != class_name:
                        continue

                    # checking each class in the package
                    if inspect.isclass(v):

                        if v in self._already_loaded:
                            continue

                        if hasattr(v, "__module__"):
                            vname = f"{v.__module__}.{v.__name__}"

                        elif hasattr(v, "__package__"):
                            vname = f"{v.__package__}.{v.__name__}"

                        else:
                            logger.warning("No module nor package for %s", v)
                            vname = v.__name__

                        if vname in self._already_loaded:
                            continue

                        self._already_loaded.add(vname)

                        try:

                            try:
                                get_process_instance(
                                    f"{module_name}.{v.__name__}"
                                )

                            except Exception:

                                if v is Node or not issubclass(v, Node):
                                    raise

                            # updating the tree's dictionary
                            path_list = module_name.split(".") + [k]
                            pkg_iter = self.packages

                            for element in path_list:

                                if element in pkg_iter.keys():
                                    pkg_iter = pkg_iter[element]

                                else:

                                    if element is path_list[-1]:
                                        pkg_iter[element] = "process_enabled"
                                        logger.info(
                                            "Detected brick: %s", element
                                        )

                                    else:
                                        pkg_iter[element] = {}
                                        pkg_iter = pkg_iter[element]

                        except Exception:
                            pass

                # check if there are subpackages, in this case explore them
                path = getattr(pkg, "__path__", None)

                if (
                    path is None
                    and hasattr(pkg, "__file__")
                    and os.path.basename(pkg.__file__).startswith("__init__.")
                ):
                    path = [os.path.dirname(pkg.__file__)]

                if path:

                    for _, modname, _ in pkgutil.iter_modules(path):

                        if modname == "__main__":
                            continue  # skip main

                        logger.info(
                            "Exploring subpackages of %s: %s.%s ...",
                            module_name,
                            module_name,
                            modname,
                        )
                        self.add_package(
                            f"{module_name}.{modname}", class_name
                        )

            except Exception:
                logger.exception(
                    "When attempting to add package %s or its modules to the "
                    "package tree, an exception was caught:",
                    module_name,
                )

            return self.packages


def _is_valid_date(date_str, date_format):
    """
    Checks if a string matches the given date format.

    :param date_str: The date string to validate.
    :type date_str: str
    :param date_format: The expected date format.
    :type date_format: str

    :return: True if the string matches the format, False otherwise.
    :rtype: bool
    """

    try:
        datetime.datetime.strptime(date_str, date_format)
        return True

    except ValueError:
        return False


def check_python_version():
    """
    Checks whether the current Python version meets the minimum requirement.

    Exits the application with an error message if the Python version is
    lower than 3.10.
    """
    min_version = (3, 10)

    if tuple(sys.version_info[:2]) < min_version:
        msg = (
            "populse_mia requires Python >= 3.10, "
            f"but Python {sys.version.split()[0]} is currently being used. "
            "Please upgrade your Python installation."
        )
        print("\n" + msg + "\n")
        logging.error(msg)
        sys.exit(1)


def check_value_type(value, value_type, is_subvalue=False):
    """
    Check whether a value is valid for the specified type.

    Values entered in a ``QTableWidget`` are normally provided as strings,
    but actual Python or Qt values may also be passed when validating
    elements of a list. For list types, a string representation of a Python
    list is parsed and each element is validated recursively.

    :param value: Value to validate. This is typically a string when the
     value comes from a table cell, but may also be a Python or Qt value.
    :type value: object
    :param value_type: Expected type of the value, including supported
     parameterized list types such as ``list[int]`` or ``list[str]``.
    :type value_type: type | types.GenericAlias
    :param is_subvalue: Whether ``value`` is an element of a list being
     validated.
    :type is_subvalue: bool

    :return: ``True`` if the value is valid for ``value_type``, ``False``
     otherwise.
    :rtype: bool
    """
    origin_type = typing.get_origin(value_type)

    # Check list types.
    if origin_type is list:

        if is_subvalue:
            element_type = typing.get_args(value_type)[0]
            return check_value_type(value, element_type)

        # Convert the textual representation to a Python list.
        if not isinstance(value, str):
            return False

        if not (value.startswith("[") and value.endswith("]")):
            return False

        try:
            value = ast.literal_eval(value)

        except (ValueError, SyntaxError):
            return False

        if not isinstance(value, list):
            return False

        element_type = typing.get_args(value_type)[0]

        return all(
            check_value_type(element, element_type, is_subvalue=True)
            for element in value
        )

    # Mapping for basic types.
    type_validators = {
        FIELD_TYPE_INTEGER: lambda v: isinstance(v, int)
        or (isinstance(v, str) and v.lstrip("-").isdigit()),
        FIELD_TYPE_FLOAT: lambda v: isinstance(v, float)
        or (
            isinstance(v, str) and v.replace(".", "", 1).lstrip("-").isdigit()
        ),
        FIELD_TYPE_BOOLEAN: lambda v: isinstance(v, bool)
        or (isinstance(v, str) and v in {"True", "False"}),
        FIELD_TYPE_STRING: lambda v: isinstance(v, str),
        FIELD_TYPE_DATE: lambda v: isinstance(v, QDate)
        or (isinstance(v, str) and _is_valid_date(v, "%d/%m/%Y")),
        FIELD_TYPE_DATETIME: lambda v: isinstance(v, QDateTime)
        or (isinstance(v, str) and _is_valid_date(v, "%d/%m/%Y %H:%M:%S.%f")),
        FIELD_TYPE_TIME: lambda v: isinstance(v, QTime)
        or (isinstance(v, str) and _is_valid_date(v, "%H:%M:%S.%f")),
    }

    return type_validators.get(value_type, lambda _: False)(value)


def dict4runtime_update(runtime_dict, project, db_filename, *tags):
    """
    Update a dictionary with tag values from the project's current collection.

    This function populates the `runtime_dict` with values associated with
    the specified tags from the `COLLECTION_CURRENT` database collection. If
    a tag is not present or its value is `None`, it is assigned the string
    "Undefined". Date values are converted to ISO-formatted strings.

    :param runtime_dict: Dictionary used to transfer data from ``list_outputs``
        method to the ``run_process_mia`` method within the bricks of the
        mia_processes library.
    :type runtime_dict: dict
    :param project: The project instance containing the database.
    :type project: Project
    :param db_filename: The name of the database file to query.
    :type db_filename: str
    :param tags: Variable number of tag names to retrieve from the database.
    :type tags: str
    """

    with project.database.data() as database_data:
        field_names = database_data.get_field_names(COLLECTION_CURRENT)

        for tag in tags:
            value = (
                database_data.get_value(COLLECTION_CURRENT, db_filename, tag)
                if tag in field_names
                else None
            )

            if isinstance(value, datetime.date):
                value = value.isoformat()

            runtime_dict[tag] = value if value is not None else "Undefined"


def get_db_field_value(project, document, field):
    """
    Retrieve the value of a specific field for a document from the project's
    database.

    :param project: The current project instance containing the database.
    :type project: Project
    :param document: The absolute path to the document.
    :type document: str
    :param field: The name of the field whose value should be retrieved.
    :type field: str

    :return: The value of the specified field for the document in the current
        collection.
    """
    project_name = project.getName()
    start_index = document.find(project_name) + len(project_name) + 1
    db_filename = document[start_index:]

    with project.database.data() as database_data:

        return database_data.get_value(COLLECTION_CURRENT, db_filename, field)


def get_document_names(project, collection):
    """
    Retrieves the names of all documents in the specified collection from the
    project's database.

    :param project: The project instance containing the database.
    :type project: Project
    :param collection: The name of the collection to query.
    :type collection: str

    :return: A list of document names in the collection.
    :rtype: list[str]
    """

    with project.database.data() as database_data:
        return database_data.get_document_names(collection)


def get_field_names(project, collection):
    """
    Retrieves the list of field names (i.e., column names) for documents in the
    specified collection of the project's database.

    :param project: The project instance containing the database.
    :type project: Project
    :param collection: The name of the collection to inspect.
    :type collection: str

    :return: A list of field names in the collection.
    :rtype: list[str]
    """

    with project.database.data() as database_data:
        return database_data.get_field_names(collection)


def get_shown_tags(project):
    """
    Retrieves the list of tags that are marked as 'shown' in the project's
    database.

    :param project: The project instance containing the database.
    :type project: Project

    :return: A list of tag names marked as shown.
    :rtype: list[str]
    """

    with project.database.data() as database_data:
        return database_data.get_shown_tags()


def get_value(project, collection, file_name, field):
    """
    Retrieves the value of a specific field from a document in the given
    collection.

    :param project: The project instance containing the database.
    :type project: Project
    :param collection: The name of the collection containing the document.
    :type collection: str
    :param file_name: The name of the document (typically the file name).
    :type file_name: str
    :param field: The name of the field whose value is to be retrieved.
    :type field: str

    :return: The value of the specified field, or None if not found.
    """

    with project.database.data() as database_data:
        return database_data.get_value(collection, file_name, field)


def launch_mia(MainWindow, Project, SavedProjects, Config, args):
    """
    Launch and run the Mia software application.

    This function is the main entry point. It:
        - Installs a custom sys.excepthook to handle uncaught exceptions.
        - Prevents multiple instances unless explicitly allowed.
        - Verifies saved projects consistency.
        - Performs project cleanup safely before destruction.
        - Creates and displays the main Qt window.
        - Ensures idempotent cleanup on exit or crash.

    All state is local and shared via closures.

    :param MainWindow: The main window class to be instantiated.
    :type MainWindow: MainWindow
    :param Project: The project class to be instantiated.
    :type Project: Project
    :param SavedProjects: The class that manages all projects saved in Mia.
    :type SavedProjects: SavedProjects
    :param Config: The class that manages Mia's configuration and properties.
    :type Config: Config
    :param args: Parsed command-line arguments.
    :type args: argparse.Namespace


    Contains:
        Inner functions:
            - _clean_up: Perform application cleanup tasks.
            - _cleanup_and_quit: Clean up application state and terminate the
              Qt event loop.
            - _my_excepthook: Handle uncaught exceptions.
            - _restore_terminal: Restore the terminal to a sane state.
            - _signal_handler: Handle termination signals to ensure graceful
              shutdown.
            - _verify_saved_projects: Verify the existence of saved projects
              on disk.
    """
    # Register the exception hook early
    previous_excepthook = sys.excepthook

    def _clean_up():
        """
        Perform application cleanup tasks.

        This function is safe to call multiple times. It updates the list of
        opened projects and releases non-GUI resources without relying on
        Qt object internals, which may already be destroyed.
        """
        nonlocal cleaned_up

        if cleaned_up:
            return

        cleaned_up = True
        config = Config()

        try:
            opened_projects = config.get_opened_projects()

            if project_folder and project_folder in opened_projects:
                opened_projects.remove(project_folder)

            config.set_opened_projects(opened_projects)

        except (ValueError, OSError):
            logger.warning("Cleanup incomplete; resetting opened projects")
            config.set_opened_projects([])

        logger.info("Clean up before closing Mia completed.")

    def _cleanup_and_quit():
        """
        Clean up application state and terminate the Qt event loop.

        This function is connected to the main window's destruction signal
        and ensures a graceful shutdown of the application.
        """

        if cleaned_up:
            return

        try:

            # Safely remove raw files while main_window/project exists
            if main_window and main_window.project:
                main_window.remove_raw_files_useless()

        except Exception:
            logger.exception(
                "Failed to remove useless raw files during shutdown"
            )

        _clean_up()
        _restore_terminal()
        sys.excepthook = previous_excepthook
        app = QApplication.instance()
        msg = "Stopping Mia..."
        logger.info(msg)
        print("\n" + msg + "\n")

        if app:
            app.quit()

    def _my_excepthook(etype, evalue, tback):
        """
        Handle uncaught exceptions.

        This custom exception hook logs the exception, performs cleanup,
        delegates to Python's default exception handler, and exits the
        application with a non-zero status code.

        :param etype: Exception class.
        :type etype: type[BaseException]
        :param evalue: Exception instance.
        :type evalue: BaseException
        :param tback: Traceback object.
        :type tback: types.TracebackType
        """
        logger.error(
            "Unhandled exception occurred",
            exc_info=(etype, evalue, tback),
        )
        _cleanup_and_quit()
        sys.__excepthook__(etype, evalue, tback)
        sys.exit(1)

    def _restore_terminal():
        """
        Restore the terminal to a sane state.

        This function resets the terminal settings to a usable configuration
        using `stty sane`. It ensures that input echoing, line endings, and
        other terminal behaviors are restored, which is especially useful if
        a library or subprocess has left the terminal in a raw or non-echoing
        mode.
        """

        try:

            if sys.stdin.isatty():
                subprocess.run(["stty", "sane"], check=False)

        except Exception:
            pass

    def _signal_handler(signum, frame):
        """
        Handle termination signals to ensure graceful shutdown.

        This handler is triggered for SIGTERM (e.g., external kill command).
        It performs necessary cleanup of application state and restores the
        terminal to a sane configuration before exiting the process.

        :param signum: The signal number received (unused).
        :type signum: int
        :param frame: The current stack frame (unused).
        :type frame: frame
        """
        _cleanup_and_quit()
        _restore_terminal()
        sys.exit(1)

    def _verify_saved_projects():
        """
        Verify the existence of saved projects on disk.

        Projects whose directories no longer exist are removed from the saved
        projects list.

        :return: Absolute paths of deleted projects.
        :rtype: list[str]
        """
        saved_projects = SavedProjects()
        deleted_projects = [
            os.path.abspath(path)
            for path in saved_projects.pathsList
            if not os.path.isdir(path)
        ]

        for path in deleted_projects:
            saved_projects.removeSavedProject(path)

        return deleted_projects

    sys.excepthook = _my_excepthook
    main_window = None  # Explicit lifecycle control
    project_folder = None  # Captured early to avoid Qt destruction issues
    cleaned_up = False  # Guard against multiple cleanups
    atexit.register(_restore_terminal)
    # Ignore problematic terminal signals
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C
    signal.signal(signal.SIGTSTP, signal.SIG_IGN)  # Ctrl+Z
    signal.signal(signal.SIGQUIT, signal.SIG_IGN)  # Ctrl+\
    signal.signal(signal.SIGTERM, _signal_handler)
    lock_file = QLockFile(
        QDir.temp().absoluteFilePath("lock_file_populse_mia.lock")
    )

    if not lock_file.tryLock(100) and not args.multi_instance:
        # software already opened in another instance
        logger.error("Another instance of Mia is already running. Exiting...")
        sys.excepthook = previous_excepthook
        return

    # no instances of the software is opened, or args.multi_instance
    # is set to True, so the list of opened projects can be cleared
    config = Config()
    config.set_opened_projects([])
    deleted_projects = _verify_saved_projects()
    project = Project(None, True)
    project_folder = project.folder  # Capture before GUI destruction
    main_window = MainWindow(project, deleted_projects=deleted_projects)
    main_window.setAttribute(Qt.WA_DeleteOnClose)
    # Ensure cleanup is triggered on window destruction
    main_window.destroyed.connect(_cleanup_and_quit)
    main_window.show()
    # Add Quit shortcut Ctrl+Q
    quit_action = QAction("Quit", main_window)
    quit_action.setShortcut("Ctrl+Q")
    quit_action.triggered.connect(_cleanup_and_quit)
    main_window.addAction(quit_action)
    # make sure to instantiate the QtThreadCall singleton from the main thread
    QtThreadCall()
    # Just start event loop
    app = QApplication.instance()

    if app is None:
        raise RuntimeError("QApplication not initialized")

    app.exec()


def message_already_exists():
    """
    Displays a message box to tell that a project name already exists.
    """

    msg = QMessageBox()
    msg.setIcon(QMessageBox.Warning)
    msg.setText("This name already exists in this parent folder")
    msg.setWindowTitle("Warning")
    msg.setStandardButtons(QMessageBox.Ok)
    msg.buttonClicked.connect(msg.close)
    msg.exec()


def remove_document(project, collection, documents):
    """
    Removes one or multiple documents from the specified collection
    in the given project's database.

    :param project: The project instance containing the database.
    :type project: Project
    :param collection: The name of the collection from which documents will be
        removed.
    :type collection: str
    :param documents: A single document name or a list of document names to
        remove.
    :type documents: str | list[str]
    """

    if isinstance(documents, str):
        documents = [documents]

    with project.database.data(write=True) as database_data:

        for document in documents:
            database_data.remove_document(collection, document)


def safe_connect(signal, slot):
    """
    Connect a Qt signal to a slot, ensuring a single connection.

    First disconnects ``signal`` from ``slot`` (if connected) to avoid
    duplicate connections, then connects them. This guarantees that the slot is
    connected exactly once.

    :param signal: The Qt signal to (re)connect.
    :param slot: The slot (callable) to connect to the signal.
    """
    safe_disconnect(signal, slot)
    signal.connect(slot)


def safe_disconnect(signal, slot):
    """
    Disconnect a Qt signal from a slot if connected.

    Attempts to disconnect ``signal`` from ``slot`` and silently ignores
    the error raised when the connection does not exist. This makes the
    operation idempotent and safe to call multiple times.

    :param signal: The Qt signal to disconnect from.
    :param slot: The slot (callable) previously connected to the signal.
    """

    try:
        signal.disconnect(slot)

    except TypeError:
        # Raised by Qt when the signal/slot connection does not exist
        pass


def set_db_field_value(project, document, tag_to_add):
    """
    Create or update a field and its value for a document in the project's
    database.

    If the specified field does not exist in the current and initial
    collections, it is added to both. The field is then assigned a value for
    the given document.

    :param project: The project instance containing the database and schema.
    :type project: Project
    :param document: The absolute path of the document.
    :type document: str
    :param tag_to_add: A dictionary describing the field with these keys:

        - 'name',
        - 'value',
        - 'default_value'
        - 'description'
        - 'field_type'
        - 'origin'
        - 'unit'
        - 'visibility'
    :type tag_to_add: dict
    """
    tag_name = tag_to_add["name"]
    project_name = project.getName()
    # fmt: off
    db_filename = document[
        document.find(project_name) + len(project_name) + 1:
    ]
    # fmt: on

    with (
        project.database.schema() as database_schema,
        database_schema.data() as database_data,
    ):

        for collection in (COLLECTION_CURRENT, COLLECTION_INITIAL):

            if tag_name not in database_data.get_field_names(collection):
                database_schema.add_field(
                    {
                        "collection_name": collection,
                        "field_name": tag_name,
                        "field_type": tag_to_add["field_type"],
                        "description": tag_to_add["description"],
                        "visibility": tag_to_add["visibility"],
                        "origin": tag_to_add["origin"],
                        "unit": tag_to_add["unit"],
                        "default_value": tag_to_add["default_value"],
                    }
                )

        if not database_data.has_document(COLLECTION_CURRENT, db_filename):

            for collection in (COLLECTION_CURRENT, COLLECTION_INITIAL):
                database_data.add_document(collection, db_filename)

        for collection in (COLLECTION_CURRENT, COLLECTION_INITIAL):
            database_data.set_value(
                collection, db_filename, {tag_name: tag_to_add["value"]}
            )


def set_filters_directory_as_default(dialog):
    """
    Sets the filters directory as default (Json files).

    :param dialog: Current file dialog.
    :type dialog: QFileDialog
    """
    filters_dir = os.path.abspath(
        os.path.join(os.curdir, "..", "..", "filters")
    )
    os.makedirs(filters_dir, exist_ok=True)
    dialog.setDirectory(filters_dir)


def set_item_data(item, value, value_type):
    """
    Convert and store a value in a browser item according to its type.

    The value is prepared according to ``value_type`` and stored in ``item``
    using its ``setData()`` method. Supported types include basic Python
    types, date and time types, and parameterized list types.

    For list types, the prepared list is converted to its string
    representation before being stored in the item.

    :param item: Browser item to update. It must provide a ``setData()``
     method.
    :type item: QStandardItem
    :param value: Value to store in the item.
    :type value: Any
    :param value_type: Expected type of the value. This can be a basic Python
     type or a parameterized list type, such as ``list[int]`` or
     ``list[datetime]``.
    :type value_type: type | types.GenericAlias

    :raises ValueError: If the value cannot be prepared or stored in the
     item.

    Contains:
        Inner functions:
            - prepare_value: Prepares a value according to its expected type,
              including handling
            - prepare_list_value: Prepares a list element according to its
              expected type.
    """
    conversion_map = {
        FIELD_TYPE_DATETIME: lambda v: (
            v
            if isinstance(v, QDateTime)
            else (
                QDateTime(v)
                if isinstance(v, FIELD_TYPE_DATETIME)
                else (
                    QDateTime(
                        FIELD_TYPE_STRING.strptime(v, "%d/%m/%Y %H:%M:%S.%f")
                    )
                    if isinstance(v, FIELD_TYPE_STRING)
                    else None
                )
            )
        ),
        FIELD_TYPE_DATE: lambda v: (
            v
            if isinstance(v, QDate)
            else (
                QDate(v)
                if isinstance(v, FIELD_TYPE_DATE)
                else (
                    QDate(FIELD_TYPE_DATETIME.strptime(v, "%d/%m/%Y").date())
                    if isinstance(v, FIELD_TYPE_STRING)
                    else None
                )
            )
        ),
        FIELD_TYPE_TIME: lambda v: (
            v
            if isinstance(v, QTime)
            else (
                QTime(v)
                if isinstance(v, FIELD_TYPE_TIME)
                else (
                    QTime(
                        FIELD_TYPE_DATETIME.strptime(v, "%H:%M:%S.%f").time()
                    )
                    if isinstance(v, FIELD_TYPE_STRING)
                    else None
                )
            )
        ),
        FIELD_TYPE_FLOAT: lambda v: FIELD_TYPE_FLOAT(v),
        FIELD_TYPE_INTEGER: lambda v: FIELD_TYPE_INTEGER(v),
        FIELD_TYPE_BOOLEAN: lambda v: FIELD_TYPE_BOOLEAN(v),
        FIELD_TYPE_STRING: lambda v: FIELD_TYPE_STRING(v),
        FIELD_TYPE_JSON: lambda v: v,
    }

    def prepare_list_value(value, element_type):
        """
        Prepare a list element according to its expected type.

        Python date and time objects are formatted as strings so that they can
        be stored as list elements. Other supported element types are converted
        using the corresponding converter from ``conversion_map``.

        :param value: List element to prepare.
        :type value: Any
        :param element_type: Expected type of the list element.
        :type element_type: type

        :return: The prepared value suitable for storing in a PyQt item.
        :rtype: Any

        :raises TypeError: If ``element_type`` is not supported.
        """

        if element_type == FIELD_TYPE_DATETIME:

            if isinstance(value, FIELD_TYPE_DATETIME):
                return value.strftime("%d/%m/%Y %H:%M:%S.%f")

            return value

        if element_type == FIELD_TYPE_DATE:

            if isinstance(value, FIELD_TYPE_DATE):
                return value.strftime("%d/%m/%Y")

            return value

        if element_type == FIELD_TYPE_TIME:

            if isinstance(value, FIELD_TYPE_TIME):
                return value.strftime("%H:%M:%S.%f")

            return value

        if element_type in conversion_map:
            converted_value = conversion_map[element_type](value)

            if converted_value is not None:
                return converted_value

        raise TypeError(f"Unsupported list element type: {element_type}")

    def prepare_value(value, expected_type):
        """
        Prepare a value according to its expected type.

        For list types, a string representation of a Python list is first
        converted to a list using ``ast.literal_eval()``. Each list element is
        then prepared according to the list's element type. For other supported
        types, the corresponding converter from ``conversion_map`` is applied.

        :param value: Value to prepare. For list types, this may be either a
         Python list or its string representation.
        :type value: Any
        :param expected_type: Expected type of the value. This can be a basic
         Python type or a parameterized list type, such as ``list[int]`` or
         ``list[datetime]``.
        :type expected_type: type | types.GenericAlias

        :return: The prepared value suitable for storing in a PyQt item.
        :rtype: Any

        :raises TypeError: If ``expected_type`` is not supported.
        """

        if get_origin(expected_type) is list:
            sub_value_type = get_args(expected_type)[0]

            if isinstance(value, FIELD_TYPE_STRING):
                value = ast.literal_eval(value)

            return [prepare_list_value(v, sub_value_type) for v in value]

        if expected_type in conversion_map:
            converted_value = conversion_map[expected_type](value)

            if converted_value is not None:
                return converted_value

        raise TypeError(f"Unsupported type: {expected_type}")

    try:
        value_prepared = prepare_value(value, value_type)

        if get_origin(value_type) is list:
            value_prepared = FIELD_TYPE_STRING(value_prepared)

        item.setData(Qt.EditRole, QVariant(value_prepared))

    except Exception as e:
        raise ValueError(f"Failed to set item data: {e}")


def set_projects_directory_as_default(dialog, Config):
    """
    Sets the projects directory as default.

    :param dialog: Current file dialog.
    :type dialog: QFileDialog
    :param Config: The class that manages Mia's configuration and properties.
    :type Config: Config
    """
    config = Config()
    projects_directory = Path(config.get_projects_save_path())
    projects_directory.mkdir(parents=True, exist_ok=True)
    dialog.setDirectory(str(projects_directory))


def table_to_database(value, value_type):
    """
    Prepares the value to the database based on its type.

    :param value: Value to convert.
    :type value: Any
    :param value_type: Value type.
    :type value_type: type | types.GenericAlias

    :return: The value converted for the database.
    :rtype: Any
    """

    if value_type == FIELD_TYPE_FLOAT:
        return float(value)

    elif value_type == FIELD_TYPE_STRING:
        return str(value)

    elif value_type == FIELD_TYPE_INTEGER:
        return int(value)

    elif value_type == FIELD_TYPE_BOOLEAN:
        return value in {"True", True} if value != "False" else False

    elif value_type == FIELD_TYPE_DATETIME:

        if isinstance(value, QDateTime):
            return value.toPyDateTime()

        if isinstance(value, str):

            try:
                return datetime.datetime.strptime(
                    value, "%d/%m/%Y %H:%M:%S.%f"
                )

            except ValueError:
                return dateutil.parser.parse(value)

    elif value_type == FIELD_TYPE_DATE:

        if isinstance(value, QDate):
            return value.toPyDate()

        if isinstance(value, str):
            return datetime.datetime.strptime(value, "%d/%m/%Y").date()

    elif value_type == FIELD_TYPE_TIME:

        if isinstance(value, QTime):
            return value.toPyTime()

        if isinstance(value, str):
            return datetime.datetime.strptime(value, "%H:%M:%S.%f").time()

    elif get_origin(value_type) is list:
        list_type = get_args(value_type)[0]
        return [
            table_to_database(v, list_type) for v in ast.literal_eval(value)
        ]

    else:
        raise TypeError(f"Unsupported type: {value_type}")


def type_name(t) -> str:
    """
    Returns the name of a type or a string representation for generic aliases.

    :param t: The type to get the name or representation for. This can be
        a regular type (e.g., ``str``, ``list``) or a generic alias
        (e.g., ``list[str]``).
    :type t: type | types.GenericAlias

    :return: The name of the type (e.g., ``'str'``) or the string
        representation  of the generic alias (e.g., ``'list[str]'``).
    :rtype: str
    """
    return str(t) if isinstance(t, types.GenericAlias) else t.__name__


def update_auto_inheritance(node, job=None):
    """
    Automatically infer database tags for output parameters from input
    parameters.

    1. **Single input case**: When only one input parameter has a database
       value, all outputs inherit from this input.
    2. **Multiple inputs with same value**: When multiple inputs exist but
       have identical database values, fallback to single input behavior.
    3. **Ambiguous case**: When multiple inputs have different database
       values, track all possible inheritance sources for user resolution.

    The process attribute ``auto_inheritance_dict`` is a dictionary filled with
    these values `{output_filename: <input_spec>}`:

        - `output_filename` is the relative filename in the database
        - `<input_spec>` can be:
            - a string: filename
            - a dict: `{input_param: input_filename}`

    ``auto_inheritance_dict`` is built automatically, and is used as a
    fallback to :class:`ProcessMIA` `inheritance_dict`, built "manually"
    (specialized for each process) in the :meth:`ProcessMIA.list_outputs`
    when the latter does not exist, or does not specify what an output
    inherits from.

    If ambiguities still subsist, the Mia infrastructure will ask the user how
    to solve them, which is not very convenient, and error-prone, thus should
    be avoided.

    :param node: The node (typically a process or process node) whose inputs
        and outputs are analyzed for tag inheritance.
    :param job: An optional job object containing parameter values to override
        or populate the node's inputs and outputs. Defaults to None.

    :return: Auto-inheritance mapping if successful and no job provided, None
        if no inheritance can be determined or job is provided (in which case
        the job object is updated in-place).
    :rtype: dict | None
    """
    # Extract process from node if needed
    process = node.process if isinstance(node, ProcessNode) else node

    if not isinstance(process, Process) or isinstance(process, Pipeline):
        # Keep only leaf processes that actually produce outputs
        return None

    # Clean up any existing auto_inheritance_dict
    if hasattr(process, "auto_inheritance_dict"):
        del process.auto_inheritance_dict

    # Validate study configuration and project
    study_config = getattr(process, "get_study_config", lambda: None)()

    if not study_config:
        return None

    project = getattr(study_config, "project", None)

    if not project:
        # No databasing, nothing to be done.
        return None

    proj_dir = Path(project.folder).resolve()

    # Extract inputs and outputs
    if isinstance(process, Process):
        inputs = process.get_inputs()
        outputs = process.get_outputs()

        # Handle ProcessMIA specific outputs
        if hasattr(process, "list_outputs") and hasattr(process, "outputs"):
            # Normally same as outputs, but it may contain an additional
            # "notInDb" key.
            outputs.update(process.outputs)

    else:
        traits = process.user_traits()
        outputs = {
            param: node.get_plug_value(param)
            for param, trait in traits.items()
            if trait.output
        }
        inputs = {
            param: node.get_plug_value(param)
            for param, trait in traits.items()
            if not trait.output
        }

    # Apply job parameter overrides if provided
    if job:

        for param_dict in [inputs, outputs]:

            for key in list(param_dict.keys()):

                if key in job.param_dict:
                    job_value = job.param_dict[key]

                    if isinstance(job_value, list) and isinstance(
                        param_dict[key], list
                    ):

                        # Update list elements
                        for i, value in enumerate(job_value):

                            if i < len(param_dict[key]):
                                param_dict[key][i] = value

                    else:
                        param_dict[key] = job_value

                elif param_dict[key] is Undefined:
                    # Remove undefined values
                    del param_dict[key]

    else:
        # Remove undefined values
        inputs = {k: v for k, v in inputs.items() if v is not Undefined}
        outputs = {k: v for k, v in outputs.items() if v is not Undefined}

    database_inputs = {}

    with project.database.data() as database_data:

        for key, value in inputs.items():
            trait = process.trait(key)

            if not is_file_trait(trait):
                continue

            # Handle both single values and lists
            paths = (
                [value]
                if isinstance(value, str)
                else (
                    [v for v in value if isinstance(v, str)]
                    if isinstance(value, list)
                    else []
                )
            )

            for path in paths:
                resolved_path = Path(path).resolve()

                if resolved_path.is_relative_to(proj_dir):
                    relative_path = resolved_path.relative_to(proj_dir)

                    if database_data.has_document(
                        collection_name=COLLECTION_CURRENT,
                        primary_key=str(relative_path),
                    ):
                        # inheritance_dict is using full paths.
                        database_inputs[key] = path
                        break
                        # TODO: What if several path values are valid ?
                        #       Currently we keep only the first element of
                        #       the plug parameters

    if not database_inputs:
        # Zero inputs are registered in the database: We cannot
        # infer outputs tags automatically. OK we leave.
        return None

    elif len(database_inputs) == 1:
        # If the process has a single input with a value in the database,
        # then we can deduce its output database tags/attributes from it.
        inheritance_source = next(iter(database_inputs.values()))

    else:
        # Several inputs are registered in the database: We cannot
        # infer outputs tags automatically too, but we mark the ambiguity
        # to ask the user later
        unique_values = set(database_inputs.values())
        inheritance_source = (
            next(iter(unique_values))
            if len(unique_values) == 1
            else database_inputs
        )

    # Build auto inheritance dictionary
    not_in_db = set(outputs.get("notInDb", []))
    auto_inheritance_dict = {}

    for plug_name, plug_value in outputs.items():

        # Skip special parameters and high-level user parameters
        if (
            plug_name == "notInDb"
            or plug_name in not_in_db
            or (
                process.trait(plug_name).userlevel is not None
                and process.trait(plug_name).userlevel > 0
            )
        ):
            continue

        trait = process.trait(plug_name)

        if not trait or not is_file_trait(trait):
            continue

        # Extract all valid file paths from plug value
        # (handles nested lists)
        valid_paths = []
        todo = [plug_value]

        while todo:
            current = todo.pop(0)

            if isinstance(current, list):
                todo.extend(current)

            elif isinstance(current, str):
                resolved_path = Path(current).resolve()

                if resolved_path.is_relative_to(proj_dir):
                    valid_paths.append(current)

        for path in valid_paths:
            auto_inheritance_dict[path] = inheritance_source

    if auto_inheritance_dict:

        if job:
            job.auto_inheritance_dict = auto_inheritance_dict

        else:
            return auto_inheritance_dict

    return None


def verCmp(first_ver, sec_ver, comp):
    """Version comparator.

    Compares two package versions according to the specified comparator:
        - 'eq': Returns True if the first version is equal to the second.
        - 'sup': Returns True if the first version is greater than or equal
          to the second.
        - 'inf': Returns True if the first version is less than or equal to
          the second.

    :param first_ver: The first version to compare (e.g., '0.13.0').
    :type first_ver: str
    :param sec_ver: The second version to compare (e.g., '0.13.0').
    :type sec_ver: str
    :param comp: The comparator to use ('sup', 'inf', 'eq').
    :type comp: str

    :return: True if the comparison condition is satisfied, False otherwise.
    :rtype: bool

    Contains:
        Inner functions:
            - normalise: Transform a version of a package to a corresponding
              list of integer.
    """

    def normalise(v):
        """Transform a version of a package to a list of integer.

        :param v: Version of a package (ex. 5.4.1).
        :type v: str

        :return: A list of integer (ex. [5, 4, 1]).
        :rtype: list[int]
        """

        v = re.sub(r"[^0-9\.]", "", v)
        return [int(x) for x in re.sub(r"(\.0+)*$", "", v).split(".")]

    first_normalised = normalise(first_ver)
    second_normalised = normalise(sec_ver)

    if comp == "eq":
        return first_normalised == second_normalised

    if comp == "sup":
        return first_normalised >= second_normalised

    if comp == "inf":
        return first_normalised <= second_normalised

    raise ValueError(f"Invalid comparison type: {comp}")


def verify_processes(nipypeVer, miaProcVer, capsulVer, Config):
    """
    Install or update to the last version available on the station, for nipype,
    capsul and mia_processes processes libraries.

    :param nipypeVer: nipype version currently installed.
    :type nipypeVer: str
    :param miaProcVer: mia_processes version currently installed.
    :type miaProcVer: str
    :param capsulVer: capsul version currently installed.
    :type capsulVer: str
    :param Config: The class that manages Mia's configuration and properties.
    :type Config: Config

    By default, Mia provides three process libraries in the pipeline library
    (available in Pipeline Manager tab). The nipype, given as it is because
    it is developed by another team (https://github.com/nipy/nipype), and
    mia_processes, capsul which are developed under the umbrella of populse
    (https://github.com/populse/mia_processes). When installing Mia in
    user mode, these three libraries are automatically installed on the
    station. The idea is to use the versioning available with pypi
    (https://pypi.org/). Thus, it is sufficient for the user to change the
    version of the library installed on the station (pip install...) to
    also change the version available in Mia. Indeed, when starting Mia, the
    verify_processes function will update the nipype, capsul and mia_processes
    libraries in the pipeline library accordingly. Currently, it is mandatory
    to have nipype, capsul and mia_processes installed in the station.

    All this information, as well as the installed versions and package
    paths are saved in the  properties_path/properties/process_config.yml file.
    When an upgrade or downgrade is performed for a package, the last
    configuration used by the user is kept (if a pipeline was visible, it
    remains so and vice versa). However, if a new pipeline is available in the
    new version it is automatically marked as visible in the library.

    Contains:
        Inner functions:
            - _deepCompDic: Keep the previous config existing before
              packages update.
    """

    def _deepCompDic(old_dic, new_dic):
        """
        Recursively compares two dictionaries and retains the previous
        configuration where applicable.

        This function is used to preserve user display preferences in the
        Pipeline Manager Editor, ensuring that configurations not updated
        or changed remain intact.

        :param old_dic: The previous package configuration.
        :type old_dic: dict
        :param new_dic: The new package configuration.
        :type new_dic: dict

        :return: True if all keys at the current level match, False if not.
        :rtype: bool
        """

        if isinstance(old_dic, str):
            return True

        for key, value in old_dic.items():

            if key in new_dic and _deepCompDic(value, new_dic[key]):
                new_dic[key] = value

    othPckg = None
    # othPckg: a list containing all packages, other than nipype, mia_processes
    #          and capsul, used during the previous launch of mia.
    pack2install = []
    # pack2install: a list containing the package (nipype and/or
    #               mia_processes and/or capsul) to install
    proc_content = None
    # proc_content: python dictionary object corresponding to the
    #               process_config.yml property file
    config = Config()
    proc_config = os.path.join(
        config.get_properties_path(), "properties", "process_config.yml"
    )
    logger.info(
        "Checking the installed version for nipype, mia_processes "
        "and capsul ..."
    )

    # Read process configuration file if it exists
    if os.path.isfile(proc_config):

        with open(proc_config) as stream:

            if version.parse(yaml.__version__) > version.parse("5.1"):
                proc_content = yaml.load(stream, Loader=yaml.FullLoader)

            else:
                proc_content = yaml.load(stream)

    if (isinstance(proc_content, dict)) and ("Packages" in proc_content):
        othPckg = [
            pkg
            for pkg in proc_content["Packages"]
            if pkg not in ["mia_processes", "nipype", "capsul"]
        ]

    # Check if packages used during the previous launch are still available
    if othPckg:

        for pckg in othPckg:

            try:
                __import__(pckg)

            except ImportError as e:

                # Attempt to update sys.path, for the processes / directory
                # currently used, and re-import
                processes_path = os.path.join(
                    config.get_properties_path(), "processes"
                )

                if processes_path not in sys.path:
                    sys.path.append(processes_path)

                    try:
                        __import__(pckg)

                        # update the Paths parameter (processes/ directory
                        # currently used) saved later in the
                        # properties_path/properties/process_config.yml file
                        if ("Paths" in proc_content) and (
                            isinstance(proc_content["Paths"], list)
                        ):

                            if processes_path not in proc_content["Paths"]:
                                proc_content["Paths"].append(processes_path)

                        else:
                            proc_content["Paths"] = [processes_path]

                        with open(proc_config, "w", encoding="utf8") as stream:
                            yaml.dump(
                                proc_content,
                                stream,
                                default_flow_style=False,
                                allow_unicode=True,
                            )

                        # Finally, the processes' directory currently used is
                        # removed from the sys.path because this directory is
                        # now added to the Paths parameter in the
                        # properties_path/properties/process_config.yml file
                        sys.path.remove(processes_path)

                    # If an exception is raised, ask the user to remove the
                    # package from the pipeline library or reload it
                    except ImportError as exc:
                        logger.warning("%s", exc)
                        msg = QMessageBox()
                        msg.setIcon(QMessageBox.Warning)
                        msg.setWindowTitle(f"populse_mia - warning: {exc}")
                        msg_path = os.path.join(processes_path, pckg)
                        msg.setText(
                            f"At least, {exc.name} has not been found "
                            f"in {msg_path}."
                            f"\nTo prevent mia crash when using it, "
                            f"please remove (see File > Package "
                            f"library manager) or load again (see More"
                            f" > Install processes) the corresponding "
                            f"process library."
                        )
                        msg.setStandardButtons(QMessageBox.Ok)
                        msg.buttonClicked.connect(msg.close)
                        msg.exec()
                        sys.path.remove(
                            os.path.join(
                                config.get_properties_path(), "processes"
                            )
                        )

                # The processes/ directory being already in the sys.path, the
                # package is certainly not properly installed in the processes
                # directory
                else:
                    logger.warning("No module named '%s'", pckg)
                    msg = QMessageBox()
                    msg.setIcon(QMessageBox.Warning)
                    msg.setWindowTitle(f"populse_mia - warning: {e}")
                    msg_path = os.path.join(
                        config.get_properties_path(), "processes"
                    )
                    msg.setText(
                        f"At least, {e.msg.split()[-1]} has not been "
                        f"found in {msg_path}."
                        f"\nTo prevent mia crash when using it, "
                        f"please remove (see File > Package "
                        f"library manager) or load again (see More"
                        f" > Install processes) the corresponding "
                        f"process library."
                    )
                    msg.setStandardButtons(QMessageBox.Ok)
                    msg.buttonClicked.connect(msg.close)
                    msg.exec()

            except SyntaxError as e:
                logger.exception(
                    "A problem is detected with the '%s' package...",
                    pckg,
                )
                trabck = "".join(traceback.format_tb(e.__traceback__))
                txt = (
                    f"A problem is detected with the '{pckg}' package...\n\n"
                    f"Traceback:\n{trabck}"
                    f"{type(e).__name__}: {e}\n\n"
                    f"This may lead to a later crash of Mia ...\n"
                    f"Do you want Mia to try to fix this issue "
                    f"automatically?\n"
                    f"Be careful, risk of destruction of the '{e.filename}' "
                    f"module!"
                )
                lineCnt = txt.count("\n")
                msg = QMessageBox()
                msg.setWindowTitle(f"populse_mia - warning: {e}")

                if lineCnt > 15:
                    scroll = QScrollArea()
                    scroll.setWidgetResizable(1)
                    content = QWidget()
                    scroll.setWidget(content)
                    layout = QVBoxLayout(content)
                    tmpLabel = QLabel(txt)
                    tmpLabel.setTextInteractionFlags(Qt.TextSelectableByMouse)
                    layout.addWidget(tmpLabel)
                    msg.layout().addWidget(
                        scroll, 0, 0, 1, msg.layout().columnCount()
                    )
                    msg.setStyleSheet(
                        "QScrollArea{min-width:550 px; min-height: 300px}"
                    )

                else:
                    msg.setText(txt)
                    msg.setIcon(QMessageBox.Warning)

                ok_button = msg.addButton(QMessageBox.Ok)
                msg.addButton(QMessageBox.No)
                msg.exec()

                if msg.clickedButton() == ok_button:

                    with open(e.filename) as file:
                        filedata = file.read()
                        filedata = filedata.replace(
                            "<undefined>", "'<undefined>'"
                        )

                    with open(e.filename, "w") as file:
                        file.write(filedata)

            except ValueError as e:
                logger.exception(
                    "A problem is detected with the '%s' package...",
                    pckg,
                )
                trabck = "".join(traceback.format_tb(e.__traceback__))
                txt = (
                    f"A problem is detected with the '{pckg}' package...\n\n"
                    f"Traceback:\n{trabck}"
                    f"{type(e).__name__}: {e}\n\n"
                    f"This may lead to a later crash of Mia ...\n"
                    f"Please, try to fix it !..."
                )
                msg = QMessageBox()
                msg.setWindowTitle(f"populse_mia - warning: {e}")
                msg.setText(txt)
                msg.setIcon(QMessageBox.Warning)
                msg.setStandardButtons(QMessageBox.Ok)
                msg.buttonClicked.connect(msg.close)
                msg.exec()

    if not isinstance(proc_content, dict) or not all(
        k in proc_content for k in ["Packages", "Versions"]
    ):
        # The process_config.yml file is corrupted or no pipeline/process
        # was available during the previous use of mia or their versions
        # are not known
        pack2install = [
            "nipype.interfaces",
            "mia_processes",
            "capsul.pipeline",
        ]
        old_nipypeVer = None
        old_miaProcVer = None
        old_capsulVer = None

    else:

        # During the previous use of Mia, nipype was not available or its
        # version was not known or its version was different from the one
        # currently available on the station
        if (
            (isinstance(proc_content, dict))
            and ("Packages" in proc_content)
            and ("nipype" not in proc_content["Packages"])
        ):
            old_nipypeVer = None
            pack2install.append("nipype.interfaces")

            if (
                (isinstance(proc_content, dict))
                and ("Versions" in proc_content)
                and ("nipype" in proc_content["Versions"])
            ):
                logger.warning(
                    "The process_config.yml file seems to be corrupted! "
                    "Let's try to fix it by installing the current nipype "
                    "processes library again in mia ..."
                )

        else:

            if (
                (isinstance(proc_content, dict))
                and ("Versions" in proc_content)
                and (proc_content["Versions"] is None)
            ) or (
                (isinstance(proc_content, dict))
                and ("Versions" in proc_content)
                and ("nipype" in proc_content["Versions"])
                and (proc_content["Versions"]["nipype"] is None)
            ):
                old_nipypeVer = None
                pack2install.append("nipype.interfaces")
                logger.warning(
                    "The process_config.yml file seems to be corrupted! "
                    "Let's try to fix it by installing the nipype processes "
                    "library again in mia ..."
                )

            elif (
                (isinstance(proc_content, dict))
                and ("Versions" in proc_content)
                and ("nipype" in proc_content["Versions"])
                and (proc_content["Versions"]["nipype"] != nipypeVer)
            ):
                old_nipypeVer = proc_content["Versions"]["nipype"]
                pack2install.append("nipype.interfaces")

        # During the previous use of mia, mia_processes was not available or
        # its version was not known or its version was different from the one
        # currently available on the station
        if (
            (isinstance(proc_content, dict))
            and ("Packages" in proc_content)
            and ("mia_processes" not in proc_content["Packages"])
        ):
            old_miaProcVer = None
            pack2install.append("mia_processes")

            if (
                (isinstance(proc_content, dict))
                and ("Versions" in proc_content)
                and ("mia_processes" in proc_content["Versions"])
            ):
                logger.warning(
                    "The process_config.yml file seems to be corrupted! "
                    "Let's try to fix it by installing the mia_processes "
                    "processes library again in mia ..."
                )

        else:

            if (
                (isinstance(proc_content, dict))
                and ("Versions" in proc_content)
                and (proc_content["Versions"] is None)
            ) or (
                (isinstance(proc_content, dict))
                and ("Versions" in proc_content)
                and ("mia_processes" in proc_content["Versions"])
                and (proc_content["Versions"]["mia_processes"] is None)
            ):
                old_miaProcVer = None
                pack2install.append("mia_processes")
                logger.warning(
                    "The process_config.yml file seems to be corrupted! "
                    "Let's try to fix it by installing the mia_processes "
                    "processes library again in mia ..."
                )

            elif (
                (isinstance(proc_content, dict))
                and ("Versions" in proc_content)
                and ("mia_processes" in proc_content["Versions"])
                and (proc_content["Versions"]["mia_processes"] != miaProcVer)
            ):
                old_miaProcVer = proc_content["Versions"]["mia_processes"]
                pack2install.append("mia_processes")

        # During the previous use of mia, capsul was not available or
        # its version was not known or its version was different from the one
        # currently available on the station
        if (
            (isinstance(proc_content, dict))
            and ("Packages" in proc_content)
            and ("capsul" not in proc_content["Packages"])
        ):
            old_capsulVer = None
            pack2install.append("capsul.pipeline")

            if (
                (isinstance(proc_content, dict))
                and ("Versions" in proc_content)
                and ("capsul" in proc_content["Versions"])
            ):
                logger.warning(
                    "The process_config.yml file seems to be corrupted! "
                    "Let's try to fix it by installing the capsul "
                    "processes library again in Mia ..."
                )

        else:

            if (
                (isinstance(proc_content, dict))
                and ("Versions" in proc_content)
                and (proc_content["Versions"] is None)
            ) or (
                (isinstance(proc_content, dict))
                and ("Versions" in proc_content)
                and ("capsul" in proc_content["Versions"])
                and (proc_content["Versions"]["capsul"] is None)
            ):
                old_capsulVer = None
                pack2install.append("capsul.pipeline")
                logger.warning(
                    "The process_config.yml file seems to be corrupted! "
                    "Let's try to fix it by installing the capsul "
                    "processes library again in Mia ..."
                )

            elif (
                (isinstance(proc_content, dict))
                and ("Versions" in proc_content)
                and ("capsul" in proc_content["Versions"])
                and (proc_content["Versions"]["capsul"] != capsulVer)
            ):
                old_capsulVer = proc_content["Versions"]["capsul"]
                pack2install.append("capsul.pipeline")

    final_pckgs = dict()  # final_pckgs: the final dic of dic with the
    final_pckgs["Packages"] = {}  # information about the installed packages,
    final_pckgs["Versions"] = {}  # their versions, and the path to access them

    for pckg in pack2install:
        package = PackagesInstall()

        if "nipype" in pckg:  # Save the packages version
            final_pckgs["Versions"]["nipype"] = nipypeVer

            if old_nipypeVer is None:
                logger.info(
                    "** Installation in Mia of the %s processes "
                    "library, %s version ...",
                    pckg,
                    nipypeVer,
                )

            else:
                logger.info(
                    "** Upgrading of the %s processes library, "
                    "from %s to %s version ...",
                    pckg,
                    old_nipypeVer,
                    nipypeVer,
                )

        if "mia_processes" in pckg:
            final_pckgs["Versions"]["mia_processes"] = miaProcVer

            if old_miaProcVer is None:
                logger.info(
                    "** Installation in Mia of the %s processes "
                    "library, %s version ...",
                    pckg,
                    miaProcVer,
                )

            else:
                logger.info(
                    "** Upgrading of the %s processes library, "
                    "from %s to %s version ...",
                    pckg,
                    old_miaProcVer,
                    miaProcVer,
                )

        if "capsul" in pckg:
            final_pckgs["Versions"]["capsul"] = capsulVer

            if old_capsulVer is None:
                logger.info(
                    "** Installing the %s processes library (version %s) "
                    "in Mia  ...",
                    pckg,
                    capsulVer,
                )

            else:
                logger.info(
                    "** Upgrading of the %s processes library, from %s to %s "
                    "version ...",
                    pckg,
                    old_capsulVer,
                    capsulVer,
                )

        logger.info("\nExploring %s ...", pckg)
        pckg_dic = package.add_package(pckg)
        # pckg_dic: a dic of dic representation of a package and its
        #           subpackages/modules
        #           Ex. {package: {subpackage: {pipeline:'process_enabled'}}}

        for item in pckg_dic:
            final_pckgs["Packages"][item] = pckg_dic[item]

    if pack2install:

        if len(pack2install) == 2:

            if not any("nipype" in s for s in pack2install):
                logger.info(
                    "** The nipype processes library in Mia is already using "
                    "the installed version %s on this station.",
                    nipypeVer,
                )

            elif not any("mia_processes" in s for s in pack2install):
                logger.info(
                    "** The mia_processes processes library in Mia is already "
                    "using the installed version %s on this station.",
                    miaProcVer,
                )

            elif not any("capsul" in s for s in pack2install):
                logger.info(
                    "** The capsul processes library in Mia is already "
                    "using the installed version %s on this station.",
                    capsulVer,
                )

        elif len(pack2install) == 1:

            if any("nipype" in s for s in pack2install):
                logger.info(
                    "** The mia_processes and capsul processes libraries are "
                    "already using the installed versions %s and %s, "
                    "respectively, in Mia on this station.",
                    miaProcVer,
                    capsulVer,
                )

            elif any("mia_processes" in s for s in pack2install):
                logger.info(
                    "** The nipype and capsul processes libraries are already "
                    "using the installed versions %s and %s, respectively, in "
                    "Mia on this station.",
                    nipypeVer,
                    capsulVer,
                )

            elif any("capsul" in s for s in pack2install):
                logger.info(
                    "** The mia_processes and nipype processes libraries are "
                    "already using the installed versions %s and %s, "
                    "respectively, in Mia on this station.",
                    miaProcVer,
                    nipypeVer,
                )

        if (isinstance(proc_content, dict)) and ("Paths" in proc_content):
            # Save the path to the packages
            final_pckgs["Paths"] = proc_content["Paths"]

        if (isinstance(proc_content, dict)) and ("Versions" in proc_content):

            if proc_content["Versions"] is None:

                for k in ("nipype", "mia_processes", "capsul"):

                    if k not in final_pckgs["Versions"]:
                        final_pckgs["Versions"][k] = None

            else:

                for item in proc_content["Versions"]:

                    if item not in final_pckgs["Versions"]:
                        final_pckgs["Versions"][item] = proc_content[
                            "Versions"
                        ][item]

        # Try to keep the previous configuration before the update
        # of the packages
        if (isinstance(proc_content, dict)) and ("Packages" in proc_content):
            _deepCompDic(proc_content["Packages"], final_pckgs["Packages"])

            for item in proc_content["Packages"]:

                if item not in final_pckgs["Packages"]:
                    final_pckgs["Packages"][item] = proc_content["Packages"][
                        item
                    ]

        with open(proc_config, "w", encoding="utf8") as stream:
            yaml.dump(
                final_pckgs,
                stream,
                default_flow_style=False,
                allow_unicode=True,
            )

    else:
        logger.info(
            "** Mia is already using the installed versions of nipype, "
            "mia_processes, and capsul on this station: %s, %s, and %s, "
            "respectively.",
            nipypeVer,
            miaProcVer,
            capsulVer,
        )


def verify_setup(
    Config,
    dev_mode,
    pypath=None,
    dot_mia_config=os.path.join(
        os.path.expanduser("~"), ".populse_mia", "configuration_path.yml"
    ),
):
    """
    Check and try to correct the configuration if necessary.

    :param Config: The class that manages Mia's configuration and properties.
    :type Config: Config
    :param dev_mode: The current developer mode. (True: dev, False: user)
    :type dev_mode: bool
    :param pypath: List of paths for the capsul config.
    :type pypath: list
    :param dot_mia_config: Path to the configuration_path.yml file.
    :type dot_mia_config: str

    Contains:
        Inner functions:
            - _browse_properties_path: The user define the properties_path
              parameter.
            - _cancel_clicked: Exit form Mia.
            - _make_default_config: Make default configuration.
            - _save_yml_file: Save data in a YAML file.
            - _verify_miaConfig: Check the config and try to fix if
              necessary.
    """

    if pypath is None:
        pypath = []

    def _browse_properties_path(dialog, checked=False):
        """
        Let the user define the properties_path parameter.

        This method, used only if the Mia configuration parameters are
        not accessible, goes with the _verify_miaConfig() function,
        which will use the value of the properties_path parameter,
        defined here.

        :param dialog: 'msg' object in the _verify_setup() function.
        :type dialog: PyQt5.QtWidgets.QDialog
        :param checked: Not used, but necessary for the connection with the
            browse button in the verify_setup()) function.
        :type checked: bool
        """
        options = QFileDialog.Options()
        options |= QFileDialog.DontUseNativeDialog
        options |= QFileDialog.ShowDirsOnly
        options |= QFileDialog.ReadOnly
        caption = (
            f"Please select a root directory for configuration, "
            f"{'dev' if dev_mode else 'user'} mode."
        )
        existDir = QFileDialog(dialog, caption)
        existDir.setFileMode(QFileDialog.DirectoryOnly)
        existDir.setFilter(
            existDir.filter()
            | QDir.AllEntries
            | QDir.Hidden
            | QDir.NoDotAndDotDot
        )
        existDir.setOptions(options)
        existDir.setDirectory(
            os.path.join(os.path.expanduser("~"), ".populse_mia")
        )

        if existDir.exec():
            dialog.file_line_edit.setText(existDir.selectedFiles()[0])

    def _cancel_clicked(dialog, checked=False):
        """
        Cancel the configuration check.

        :param dialog: 'msg' object in the _verify_setup() function.
        :type dialog: PyQt5.QtWidgets.QDialog
        :param checked: Not used, but necessary for the connection with the
         cancel button in the verify_setup() function.
        :type checked: bool
        """
        dialog.close()
        logger.error(
            "No configuration has been detected. Mia is shutting down..."
        )
        sys.exit(0)

    def _make_default_config(dialog):
        """
        Create default configuration files and directories.

        Default directories (properties_path/properties and
        properties_path/processes/User_processes), configuration files
        (properties_path/properties/saved_projects.yml and
        properties_path/properties/config.yml) and
        properties_path/processes/User_processes__init__.py are created
        only if they do not exist (they are not overwritten if they already
        exist).

        :param dialog: 'msg' in the main function)
        :type dialog: PyQt5.QtWidgets.QDialog
        """

        properties_path = dialog.file_line_edit.text().rstrip(os.sep)

        if properties_path.endswith(os.sep):
            properties_path = dialog.file_line_edit.text().rstrip(os.sep)
            dialog.file_line_edit.setText(properties_path)

        if dev_mode is True:

            if not os.path.split(properties_path)[-1] == "dev":
                properties_path = os.path.join(properties_path, "dev")

            else:
                dialog.file_line_edit.setText(os.path.dirname(properties_path))

        else:

            if not os.path.split(properties_path)[-1] == "usr":
                properties_path = os.path.join(properties_path, "usr")

            else:
                dialog.file_line_edit.setText(os.path.dirname(properties_path))

        # properties folder management / initialisation:
        properties_dir = os.path.join(properties_path, "properties")

        if not os.path.exists(properties_dir):
            os.makedirs(properties_dir, exist_ok=True)
            logger.info("The %s directory is created...", properties_dir)

        config_files = [
            ("saved_projects.yml", {"paths": []}),
            (
                "config.yml",
                "gAAAAABd79UO5tVZSRNqnM5zzbl0KDd7Y98KCSKCNizp9aDq"
                "ADs9dAQHJFbmOEX2QL_jJUHOTBfFFqa3OdfwpNLbvWNU_rR0"
                "VuT1ZdlmTYv4wwRjhlyPiir7afubLrLK4Jfk84OoOeVtR0a5"
                "a0k0WqPlZl-y8_Wu4osHeQCfeWFKW5EWYF776rWgJZsjn3fx"
                "Z-V2g5aHo-Q5aqYi2V1Kc-kQ9ZwjFBFbXNa1g9nHKZeyd3ve"
                "6p3RUSELfUmEhS0eOWn8i-7GW1UGa4zEKCsoY6T19vrimiuR"
                "Vy-DTmmgzbbjGkgmNxB5MvEzs0BF2bAcina_lKR-yeICuIqp"
                "TSOBfgkTDcB0LVPBoQmogUVVTeCrjYH9_llFTJQ3ZtKZLdeS"
                "tFR5Y2I2ZkQETi6m-0wmUDKf-KRzmk6sLRK_oz6GmuTAN8A5"
                "1au2v1M=",
            ),
        ]

        for filename, content in config_files:
            file_path = os.path.join(properties_dir, filename)

            if not os.path.exists(file_path):
                _save_yml_file(content, file_path)
                logger.info("The %s file is created...", file_path)

        # processes/User_processes folder management / initialisation:
        user_processes_dir = os.path.join(
            properties_path, "processes", "User_processes"
        )

        if not os.path.exists(user_processes_dir):
            os.makedirs(user_processes_dir, exist_ok=True)
            logger.info("The %s directory is created...", user_processes_dir)

        init_file = os.path.join(user_processes_dir, "__init__.py")

        if not os.path.exists(init_file):
            Path(init_file).touch()
            logger.info("The %s file is created...", init_file)

        logger.info("Default configuration checked!")

    def _save_yml_file(content, file_path):
        """Save data in a YAML file.

        :param content: The content of the file_path.
        :type content: dict
        :param file_path: A .yml file path.
        :type file_path: str
        """

        with open(file_path, "w", encoding="utf8") as configfile:
            yaml.dump(
                content,
                configfile,
                default_flow_style=False,
                allow_unicode=True,
            )

    def _verify_miaConfig(dialog=None, checked=False):
        """
        Check the config is not corrupted and try to fix if necessary.

        The purpose of this method is twofold. First, it allows to
        update the obsolete values for some parameters of the
        properties_path/properties/config.yml file. Secondly, it allows
        to correct the value of the properties_user_path / properties_dev_path
        parameter in the ~/.populse_mia/configuration_path.yml file.

        This method goes with the _browse_properties_path() function, the
        latter having allowed the definition of the properties_path parameter,
        the objective here is to check if the value of this parameter is valid.
        The properties_path parameters are saved in the
        ~/.populse_mia/configuration_path.yml file (the properties_user_path
        or the properties_dev_path parameter is mandatory).
        Then the data in the properties/config.yml file are checked. If an
        exception is raised during the _verify_miaConfig function, the
        "Properties path selection" window is not closed and the user is again
        prompted to set the properties_path parameter.

        :param dialog: 'msg' object  in the verify_setup() function.
        :type dialog: PyQt5.QtWidgets.QDialog
        :param checked: Not used, but necessary for the connection with the OK
            button in the verify_setup() function.
        :type checked: bool
        """

        save_flag = False
        config = None

        if dialog:

            if not dialog.file_line_edit.text():
                # FIXME: Shouldn't we carry out a more thorough invalidity
                #        check (we're only checking the empty
                #        string here)?
                logger.warning(
                    "Warning: configuration root directory is invalid..."
                )
                msg = QMessageBox()
                msg.setIcon(QMessageBox.Warning)
                msg.setWindowTitle("Mia configuration Error")
                msg.setText("No configuration path found...")
                msg.exec()
                return

            with open(dot_mia_config) as stream:

                try:

                    if verCmp(yaml.__version__, "5.1", "sup"):
                        mia_home_properties_path = yaml.load(
                            stream, Loader=yaml.FullLoader
                        )

                    else:
                        mia_home_properties_path = yaml.load(stream)

                    if mia_home_properties_path is None or not isinstance(
                        mia_home_properties_path, dict
                    ):
                        raise yaml.YAMLError(
                            f"\nThe '{dot_mia_config}' file seems to be "
                            f"corrupted...\n"
                        )

                except yaml.YAMLError:
                    logger.warning(
                        "\n %s cannot be read, the path to the properties has "
                        "not been found...",
                        dot_mia_config,
                    )
                    mia_home_properties_path = dict()

            mia_home_properties_path_new = dict()

            try:
                _make_default_config(dialog)

            except Exception:
                logger.exception("Automatic configuration failed.")
                msg = QMessageBox()
                msg.setIcon(QMessageBox.Warning)
                msg.setWindowTitle("Mia configuration Error")
                msg.setText("Automatic configuration failed.")
                msg.exec()
                return

            if dev_mode:
                mia_home_properties_path_new["properties_dev_path"] = (
                    dialog.file_line_edit.text()
                )

            else:
                mia_home_properties_path_new["properties_user_path"] = (
                    dialog.file_line_edit.text()
                )

            mia_home_properties_path = {
                **mia_home_properties_path,
                **mia_home_properties_path_new,
            }
            key_to_del = [
                k
                for k, v in mia_home_properties_path.items()
                if k not in ("properties_dev_path", "properties_user_path")
            ]

            for k in key_to_del:
                del mia_home_properties_path[k]

            logger.info("New values in %s: ", dot_mia_config)

            for key, value in mia_home_properties_path_new.items():
                logger.info("- %s: %s", key, value)

            print()
            _save_yml_file(mia_home_properties_path, dot_mia_config)

            try:
                config = Config()

                # Check properties/config.yml by checking if
                # key == 'name' / value == 'MIA':
                if config.config["name"] != "MIA":
                    raise yaml.YAMLError(
                        f"\nThe '{dot_mia_config}' file seems to be "
                        f"corrupted...\n"
                    )

                if not config.get_admin_hash():
                    config.set_admin_hash(ph.hash(default_password))

            except Exception:
                logger.exception(
                    "Could not load the properties/config.yml file."
                )
                msg = QMessageBox()
                msg.setIcon(QMessageBox.Warning)
                msg.setWindowTitle("Mia configuration Error")
                msg.setText("No configuration path found...")
                msg.exec()
                return

            else:
                dialog.close()

        else:
            config = Config()

            # Check properties/config.yml by checking if
            # key == 'name' / value == 'MIA':
            if config.config["name"] != "MIA":
                raise yaml.YAMLError(
                    f"\nThe '{dot_mia_config}' file seems to be "
                    f"corrupted...\n"
                )

            if not config.get_admin_hash():
                config.set_admin_hash(ph.hash(default_password))

        if config is not None:

            for key, value in config.config.items():

                # Patch for obsolete values
                if value == "no":
                    save_flag = True
                    config.config[key] = False

                if value == "yes":
                    save_flag = True
                    config.config[key] = True

            if save_flag is True:
                config.saveConfig()

    # The directory in which the configuration is located must be
    # declared in ~/.populse_mia/configuration_path.yml
    # dot_mia_config = os.path.join(
    #     os.path.expanduser("~"), ".populse_mia", "configuration_path.yml"
    # )

    # ~/.populse_mia/configuration_path.yml management/initialisation
    if not os.path.exists(os.path.dirname(dot_mia_config)):
        os.mkdir(os.path.dirname(dot_mia_config))
        logger.info(
            "The %s directory has been created.",
            os.path.dirname(dot_mia_config),
        )
        Path(dot_mia_config).touch()

    if not os.path.exists(dot_mia_config):
        Path(dot_mia_config).touch()

    try:

        # Just to check if dot_mia_config file is well readable/writeable
        with open(dot_mia_config) as stream:

            if version.parse(yaml.__version__) > version.parse("5.1"):
                mia_home_properties_path = yaml.load(
                    stream, Loader=yaml.FullLoader
                )

            else:
                mia_home_properties_path = yaml.load(stream)

        if mia_home_properties_path is None:
            raise yaml.YAMLError(
                f"\nThe '{dot_mia_config}' file seems to be "
                f"corrupted or the configuration has never "
                f"been initialized...\n"
            )

        if dev_mode and "properties_dev_path" not in mia_home_properties_path:
            raise yaml.YAMLError(
                f"\nNo properties path found in {dot_mia_config}...\n"
            )

        elif (
            not dev_mode
            and "properties_user_path" not in mia_home_properties_path
        ):
            raise yaml.YAMLError(
                f"\nNo properties path found in {dot_mia_config}...\n"
            )

        _save_yml_file(mia_home_properties_path, dot_mia_config)
        _verify_miaConfig()

    except Exception:
        # The ~/.populse_mia/configuration_path.yml or the
        # properties/config.yml file does not exist or could not be
        # read correctly.
        #
        # FIXME: We may need a more specific exception class to catch here.
        logger.exception(
            "Failed to load %s or process its configuration parameters.",
            dot_mia_config,
        )
        # Open a popup to select the properties root directory.
        msg = QDialog()
        msg.setWindowTitle("populse_mia - Properties Path Selection")
        vbox_layout = QVBoxLayout()
        hbox_layout = QHBoxLayout()
        file_label = QLabel(
            "No configuration parameters were found. Please select a root "
            "directory for the configuration."
        )
        msg.file_line_edit = QLineEdit()
        msg.file_line_edit.setText(os.path.dirname(dot_mia_config))
        msg.file_line_edit.setFixedWidth(400)
        file_button = QPushButton("Browse")
        file_button.clicked.connect(partial(_browse_properties_path, msg))
        vbox_layout.addWidget(file_label)
        hbox_layout.addWidget(msg.file_line_edit)
        hbox_layout.addWidget(file_button)
        vbox_layout.addLayout(hbox_layout)
        hbox_layout = QHBoxLayout()
        msg.ok_button = QPushButton("OK")
        msg.ok_button.clicked.connect(partial(_verify_miaConfig, msg))
        msg.cancel_button = QPushButton("Cancel")
        msg.cancel_button.clicked.connect(partial(_cancel_clicked, msg))
        hbox_layout.addWidget(msg.cancel_button)
        hbox_layout.addWidget(msg.ok_button)
        vbox_layout.addLayout(hbox_layout)
        msg.setLayout(vbox_layout)
        msg.exec()

    # Adding personal libraries User_processes (and others if any) to sys.path
    # and to pypath.
    config = Config()
    properties_path = config.get_properties_path()
    user_proc = os.path.join(properties_path, "processes")

    if os.path.isdir(user_proc):
        user_proc_dir = os.listdir(user_proc)

        if user_proc_dir:
            sys.path.append(user_proc)
            pypath.append(user_proc)

            for elt in user_proc_dir:
                logger.info(
                    "  . Using the %s package from %s ...", elt, user_proc
                )

        del user_proc_dir

        try:
            del elt

        except NameError:
            # There's nothing in the "processes" directory! Let's try to fix
            #  it and put at least one valid directory User_processes
            os.mkdir(os.path.join(user_proc, "User_processes"))
            Path(
                os.path.join(user_proc, "User_processes", "__init__.py")
            ).touch()

    if pypath:
        config.get_capsul_engine()
        c = config.get_capsul_config()
        pc = (
            c.setdefault("engine", {})
            .setdefault("global", {})
            .setdefault("capsul.engine.module.python", {})
            .setdefault("python", {})
        )
        pc["executable"] = sys.executable
        pc["config_id"] = "python"
        pc["config_environment"] = "global"

        if "path" in pc:
            matches = [
                "capsul",
                "mia_processes",
                "populse_mia",
                os.path.join("populse_db", "python"),
                os.path.join("soma-base", "python"),
                os.path.join("soma-workflow", "python"),
                os.path.join("populse_mia", "processes"),
            ]

            for i in pc["path"]:

                if i not in pypath and not any(x in i for x in matches):
                    pypath.append(i)

        pc["path"] = pypath
        logger.info("Changed python conf: %s", pc)
        config.update_capsul_config()
        config.saveConfig()
