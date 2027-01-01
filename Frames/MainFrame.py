import html
import multiprocessing
import re
import shutil
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import List, Dict, Set, Tuple

import requests
import wx
import wx.dataview as dv
import wx.grid
import wx.stc as stc
from wx import ToolBarToolBase
from wx._core import StatusBar, ToolBar, MouseEvent
from wx.svg import SVGimage

from Constants import Constants
from Constants import Strings
from Constants.Constants import EVT_CHECKBOX_CHANGED
from Constants.Events import Events
from Containers.Document import Document
from Containers.ListItemPanel import ListItemPanel
from Containers.SidePanel import SidePanel
from Containers.Word import Word
from Dialogs.AboutDialog import AboutDialog
from Dialogs.LLMConfigDialog import LLMConfigDialog
from Dialogs.NotesEditorDialog import NotesEditorDialog
from Dialogs.WordInfoDialog import WordInfoDialog
from Dialogs.WordListEditDialog import WordListEditDialog
from Resources.Fetch import Fetch
from Threads.LLMThread import LLMThread
from Threads.LoadFileProcess import LoadFileProcess
from Threads.SaveFileProcess import SaveFileProcess
from Threads.StatisticsProcess import StatisticsProcess
from Threads.WordDataProcess import WordDataProcess
from Tools.Config import Config


# todo inspect code

class MainFrame(wx.Frame):
    """
    Main user interface class.
    """

    def __init__(self):
        """
        User interface constructor.
        """
        super(MainFrame, self).__init__(None, title=Strings.app_title.format(Strings.status_no_document))

        self._current_document: Document | None = None
        # Ready is set to True when the editor is enabled.
        self._ready: bool = False

        self._main_text_field: stc.StyledTextCtrl | None = None
        self._repetition_selector: wx.SpinCtrl | None = None
        self._min_repeated_word_length_selector: wx.SpinCtrl | None = None
        self._max_repeated_word_length_selector: wx.SpinCtrl | None = None
        self._line_distance_selector: wx.SpinCtrl | None = None
        self._search_text_field: wx.TextCtrl | None = None
        self._log_text_field: wx.TextCtrl | None = None
        self._input_text_field: wx.TextCtrl | None = None
        self._search_button_up: wx.BitmapButton | None = None
        self._search_button_down: wx.BitmapButton | None = None
        self._search_case: wx.CheckBox | None = None
        self._panel_sort_a_z: wx.CheckBox | None = None
        self._unselect_words: wx.Button | None = None
        self._auto_select_words: wx.Button | None = None
        self._search_results: wx.StaticText | None = None
        self._status_bar: StatusBar | None = None
        self._toolbar: ToolBar | None = None
        self._tools: List[wx.ToolBarToolBase] = []
        self._menu_items: List[wx.MenuItem] = []
        self._side_word_list: SidePanel | None = None
        self._side_word_border_sizer: wx.StaticBoxSizer | None = None
        self._splitter: wx.SplitterWindow | None = None
        self._coloring_spinner: wx.ActivityIndicator | None = None
        self._ai_spinner: wx.ActivityIndicator | None = None
        self._notes_indicator: wx.StaticText | None = None
        self._search_button_cancel: wx.Button | None = None

        # Sub-processes:
        # SimpleQueue does not use background feeder thread and does not need special exit handling.
        self._process_result_queue = multiprocessing.SimpleQueue()
        self._load_file_process: LoadFileProcess | None = None
        self._save_file_process: SaveFileProcess | None = None
        self._statistics_process: StatisticsProcess | None = None
        self._word_data_process: WordDataProcess | None = None

        # Used for undo.
        self._style_history: Dict = {}
        self._action_token: int = 0

        # Used for llm input history.
        self._llm_history = ['' for _ in range(Constants.llm_history_size)]
        self._llm_history_index = Constants.llm_history_size - 1

        # Custom IDs
        self._id_add_ignore = wx.NewId()
        self._id_add_names = wx.NewId()
        self._id_del_ignore = wx.NewId()
        self._id_del_names = wx.NewId()
        self._id_limits = wx.NewId()
        self._id_llm_synonym = wx.NewId()
        self._id_llm_copy = wx.NewId()
        self._id_log_clear = wx.NewId()
        self._id_clear_red_marks = wx.NewId()
        self._id_clear_yellow_marks = wx.NewId()
        self._id_unselect_all_list = wx.NewId()
        self._id_auto_select_list = wx.NewId()
        self._id_tests = wx.NewId()
        self._id_mark = wx.NewId()
        self._id_unmark = wx.NewId()
        self._id_info = wx.NewId()
        self._id_synonym_ids = []

        # Marker IDs
        self._marker_current_line: int = 1
        self._marker_red_line: int = 2
        self._marker_yellow_line: int = 5
        self._marked_red_lines: Set[int] = set()

        self._available_indicators: Set[int] = set()
        self._selected_words: List[str] = []
        self._last_selected_words: bool = False
        self._coloring_tool_off: bool = True
        self._log_up: bool = False

        # Used for repeated word marking
        self._word_counts: Dict[bytes, int] = {}
        self._spans_by_word: defaultdict[bytes, List[Tuple[int, int]]] = defaultdict(list)
        self._lines_by_word: defaultdict[bytes, List[int]] = defaultdict(list)
        self._fitting_words: Dict[str, ListItemPanel] = {}
        self._list_words: List[bytes] = []
        # List of panels displayed in the side panel. This is updated according to the list words above.
        self._word_data: Dict[bytes, ListItemPanel] = {}

        self._notes_dialog: NotesEditorDialog | None = None
        self._notes_open: bool = False

        self._found_words: List[tuple[tuple[int, int], int]] = []
        self._found_last_index = 0

        self._llm_thread: LLMThread | None = None
        self._statistics_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._on_statistics_timer_handler, self._statistics_timer)

        self._idle_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._on_idle_timer_handler, self._idle_timer)

        self._autosave_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._on_autosave_timer_handler, self._autosave_timer)

        self.Bind(Events.EVT_NOTES_CLOSED, self._notes_closed_handler)
        self.Bind(Events.EVT_TEXT_CHANGED, self._notes_changed_handler)

        # Init layout:
        self.SetIcon(wx.Icon(Fetch.get_resource_path('icon.ico'), wx.BITMAP_TYPE_ICO))
        self._init_menu_bar()
        self._init_main_layout()
        self._init_tool_bar()
        self._init_status_bar()
        self._init_styles()
        self._disable_editor()
        self._set_status_text(Strings.status_ready, 0)
        self._set_status_text(Strings.status_no_document, 1)
        self._start_queue_listener()

        # Catch escape key.
        id_escape = wx.NewIdRef()
        escape_entry = wx.AcceleratorEntry(wx.ACCEL_NORMAL, wx.WXK_ESCAPE, id_escape)
        accel_tbl = wx.AcceleratorTable([escape_entry])
        self.SetAcceleratorTable(accel_tbl)

        # 4. Bind the menu event to that ID
        self.Bind(wx.EVT_MENU, self._on_escape, id=id_escape)

        # Load configuration on startup.
        try:
            self._config = Config()
            if self._config.get_last_file() != Path():
                wx.CallAfter(self._on_fully_loaded)
            self.post_message(Strings.msg_init, Constants.msg_ok)

            # Load last window position and size. Position does not work under wayland.
            self.SetPosition(self._config.get_position())
            size = self._config.get_size()
            if size == (-1, -1):
                self.Maximize()
            else:
                self.SetSize(size)
        except PermissionError as _:
            self._show_error_ok_dialog(Strings.err_config_file)
        self.SetMinClientSize(Constants.main_window_size)

    # Layout -----------------------------------------------------------------------------------------------------------
    def _init_menu_bar(self) -> None:
        """
        Menu bar initialization.
        :return: None
        """
        # Init menu bar.
        menubar = wx.MenuBar()

        # File menu:
        file_menu = wx.Menu()
        # Standard id will automatically add an icon and a shortcut.
        # Last parameter defines the short help string that is displayed on the statusbar.
        file_menu_item_new = file_menu.Append(wx.ID_NEW, Strings.menu_item_new, Strings.menu_item_new_hint)
        self._menu_items.append(file_menu_item_new)
        file_menu_item_open = file_menu.Append(wx.ID_OPEN, Strings.menu_item_open, Strings.menu_item_open_hint)
        self._menu_items.append(file_menu_item_open)
        file_menu_item_save = file_menu.Append(wx.ID_SAVE, Strings.menu_item_save, Strings.menu_item_save_hint)
        self._menu_items.append(file_menu_item_save)
        file_menu_item_save_as = file_menu.Append(wx.ID_SAVEAS, Strings.menu_item_save_as,
                                                  Strings.menu_item_save_as_hint)
        self._menu_items.append(file_menu_item_save_as)
        file_menu.AppendSeparator()
        file_menu_item_quit = file_menu.Append(wx.ID_EXIT, Strings.menu_item_quit, Strings.menu_item_quit_hint)
        self._menu_items.append(file_menu_item_quit)

        # Edit menu:
        edit_menu = wx.Menu()
        edit_menu_item_undo = edit_menu.Append(wx.ID_UNDO, Strings.menu_item_undo, Strings.menu_item_undo_hint)
        self._menu_items.append(edit_menu_item_undo)
        edit_menu_item_redo = edit_menu.Append(wx.ID_REDO, Strings.menu_item_redo, Strings.menu_item_redo_hint)
        self._menu_items.append(edit_menu_item_redo)
        edit_menu.AppendSeparator()

        edit_menu_item_bold = edit_menu.Append(wx.ID_BOLD, Strings.menu_item_bold, Strings.menu_item_bold_hint)
        entry = wx.AcceleratorEntry(wx.ACCEL_CTRL, ord('b'), wx.ID_BOLD)
        edit_menu_item_bold.SetAccel(entry)
        self._menu_items.append(edit_menu_item_bold)

        edit_menu_item_italic = edit_menu.Append(wx.ID_ITALIC, Strings.menu_item_italic, Strings.menu_item_italic_hint)
        entry = wx.AcceleratorEntry(wx.ACCEL_CTRL, ord('i'), wx.ID_ITALIC)
        edit_menu_item_italic.SetAccel(entry)
        self._menu_items.append(edit_menu_item_italic)
        edit_menu_item_remove_styles = edit_menu.Append(wx.ID_CLEAR, Strings.menu_item_clear,
                                                        Strings.menu_item_clear_hint)
        self._menu_items.append(edit_menu_item_remove_styles)
        edit_menu.AppendSeparator()

        self._id_ignored = wx.NewId()
        edit_menu_item_ignored = edit_menu.Append(self._id_ignored, Strings.menu_item_edit_words_ignored,
                                                  Strings.menu_item_edit_words_ignored_hint)
        self._menu_items.append(edit_menu_item_ignored)
        self._id_names = wx.NewId()
        edit_menu_item_names = edit_menu.Append(self._id_names, Strings.menu_item_edit_words_names,
                                                Strings.menu_item_edit_words_names_hint)
        self._menu_items.append(edit_menu_item_names)
        self._id_edit_synonyms = wx.NewId()
        edit_menu_item_synonyms = edit_menu.Append(self._id_edit_synonyms, Strings.menu_item_edit_words_synonyms,
                                                   Strings.menu_item_edit_words_synonyms_hint)
        self._menu_items.append(edit_menu_item_synonyms)

        # Tools menu:
        tools_menu = wx.Menu()
        tools_menu_item_notes = tools_menu.Append(wx.ID_CONTEXT_HELP, Strings.menu_item_notes,
                                                  Strings.menu_item_notes_hint)
        self._menu_items.append(tools_menu_item_notes)
        tools_menu.AppendSeparator()
        tools_menu_item_words = tools_menu.Append(wx.ID_INFO, Strings.menu_item_word_list,
                                                  Strings.menu_item_word_list_hint)
        self._menu_items.append(tools_menu_item_words)
        tools_menu_item_reset = tools_menu.Append(wx.ID_RESET, Strings.menu_item_reset,
                                                  Strings.menu_item_reset_hint)
        self._menu_items.append(tools_menu_item_reset)
        tools_menu.AppendSeparator()
        tools_menu_item_tests = tools_menu.Append(self._id_tests, Strings.menu_item_tests,
                                                  Strings.menu_item_tests_hint)
        entry = wx.AcceleratorEntry(wx.ACCEL_CTRL, ord('p'), self._id_tests)
        tools_menu_item_tests.SetAccel(entry)
        self._menu_items.append(tools_menu_item_tests)
        tools_menu_item_log = tools_menu.Append(wx.ID_UP, Strings.menu_item_log_open,
                                                Strings.menu_item_log_hint)
        entry = wx.AcceleratorEntry(wx.ACCEL_CTRL, ord(','), wx.ID_UP)
        tools_menu_item_log.SetAccel(entry)
        self._menu_items.append(tools_menu_item_log)
        tools_menu_item_log_clear = tools_menu.Append(self._id_log_clear, Strings.menu_item_log_clear,
                                                      Strings.menu_item_log_open_hint)
        entry = wx.AcceleratorEntry(wx.ACCEL_CTRL, ord('.'), self._id_log_clear)
        tools_menu_item_log_clear.SetAccel(entry)
        self._menu_items.append(tools_menu_item_log_clear)
        tools_menu.AppendSeparator()
        tools_menu_item_llm_config = tools_menu.Append(wx.ID_SETUP, Strings.menu_item_config_llm,
                                                       Strings.menu_item_config_llm_hint)
        self._menu_items.append(tools_menu_item_llm_config)
        tools_menu_item_llm_connect = tools_menu.Append(wx.ID_EXECUTE, Strings.menu_item_connect_llm,
                                                        Strings.menu_item_connect_llm_hint)
        self._menu_items.append(tools_menu_item_llm_connect)
        tools_menu.AppendSeparator()
        tools_menu_item_mark_line = tools_menu.Append(wx.ID_ADD, Strings.menu_item_mark,
                                                      Strings.menu_item_mark_hint)
        entry = wx.AcceleratorEntry(wx.ACCEL_CTRL, ord('m'), wx.ID_ADD)
        tools_menu_item_mark_line.SetAccel(entry)
        self._menu_items.append(tools_menu_item_mark_line)
        tools_menu_item_clear_red_marks = tools_menu.Append(self._id_clear_red_marks, Strings.menu_item_clear_red_marks,
                                                            Strings.menu_item_clear_red_marks_hint)
        self._menu_items.append(tools_menu_item_clear_red_marks)
        tools_menu_item_clear_yellow_marks = tools_menu.Append(self._id_clear_yellow_marks,
                                                               Strings.menu_item_clear_yellow_marks_hint)
        entry = wx.AcceleratorEntry(wx.ACCEL_CTRL, ord('k'), self._id_clear_yellow_marks)
        tools_menu_item_clear_yellow_marks.SetAccel(entry)
        self._menu_items.append(tools_menu_item_clear_yellow_marks)

        self.Bind(wx.EVT_MENU, lambda _on_log_clear: self._log_text_field.Clear(), id=self._id_log_clear)

        # About menu:
        about_menu = wx.Menu()
        about_menu_item_about = about_menu.Append(wx.ID_ABOUT, Strings.menu_item_about, Strings.menu_item_about_hint)
        self._menu_items.append(about_menu_item_about)

        menubar.Append(file_menu, Strings.menu_file)
        menubar.Append(edit_menu, Strings.menu_edit)
        menubar.Append(tools_menu, Strings.menu_tools)
        menubar.Append(about_menu, Strings.menu_about)

        # Bind menu item handlers.
        # File menu:
        self.Bind(wx.EVT_MENU, self._quit_handler, file_menu_item_quit)
        self.Bind(wx.EVT_MENU, self._open_file_handler, file_menu_item_open)
        self.Bind(wx.EVT_MENU, self._save_file_handler, file_menu_item_save)
        self.Bind(wx.EVT_MENU, self._save_as_file_handler, file_menu_item_save_as)
        self.Bind(wx.EVT_MENU, self._new_file_handler, file_menu_item_new)

        # Edit menu:
        self.Bind(wx.EVT_MENU, self._clear_styles_handler, edit_menu_item_remove_styles)
        self.Bind(wx.EVT_MENU, self._undo_handler, edit_menu_item_undo)
        self.Bind(wx.EVT_MENU, self._redo_handler, edit_menu_item_redo)
        self.Bind(wx.EVT_MENU, self._make_bold_handler, edit_menu_item_bold)
        self.Bind(wx.EVT_MENU, self._make_italic_handler, edit_menu_item_italic)
        self.Bind(wx.EVT_MENU, self._edit_words_handler, edit_menu_item_names)
        self.Bind(wx.EVT_MENU, self._edit_words_handler, edit_menu_item_ignored)
        self.Bind(wx.EVT_MENU, self._edit_words_handler, edit_menu_item_synonyms)

        # Tools menu:
        self.Bind(wx.EVT_MENU, self._info_word_counts_handler, tools_menu_item_words)
        self.Bind(wx.EVT_MENU, self._reset_limits_handler, tools_menu_item_reset)
        self.Bind(wx.EVT_MENU, self._log_handler, tools_menu_item_log)
        self.Bind(wx.EVT_MENU, self._llm_config_handler, tools_menu_item_llm_config)
        self.Bind(wx.EVT_MENU, self._llm_test_handler, tools_menu_item_llm_connect)
        self.Bind(wx.EVT_MENU, self._mark_line_red_handler, tools_menu_item_mark_line)
        self.Bind(wx.EVT_MENU, self._clear_red_marks_handler, tools_menu_item_clear_red_marks)
        self.Bind(wx.EVT_MENU, self._clear_yellow_marks_handler, tools_menu_item_clear_yellow_marks)
        self.Bind(wx.EVT_MENU, self._notes_open_handler, tools_menu_item_notes)
        self.Bind(wx.EVT_MENU, self._save_file_handler, tools_menu_item_tests)

        # About menu:
        self.Bind(wx.EVT_MENU, self._about_handler, about_menu_item_about)

        self.SetMenuBar(menubar)

    def _init_tool_bar(self) -> None:
        """
        Toolbar initialization.
        :return: None
        """
        self._toolbar = self.CreateToolBar(style=wx.TB_DEFAULT_STYLE)
        assert self._toolbar is not None

        new_tool: wx.ToolBarToolBase = self._toolbar.AddTool(wx.ID_NEW, Strings.menu_item_new,
                                                             self._scale_icon('new.svg',
                                                                              Constants.icon_tool_width,
                                                                              Constants.icon_tool_height),
                                                             Strings.menu_item_new)
        self._tools.append(new_tool)

        open_tool: wx.ToolBarToolBase = self._toolbar.AddTool(wx.ID_OPEN, Strings.menu_item_open,
                                                              self._scale_icon('open.svg',
                                                                               Constants.icon_tool_width,
                                                                               Constants.icon_tool_height),
                                                              Strings.menu_item_open)
        self._tools.append(open_tool)

        save_tool: wx.ToolBarToolBase = self._toolbar.AddTool(wx.ID_SAVE, Strings.menu_item_save,
                                                              self._scale_icon('save.svg',
                                                                               Constants.icon_tool_width,
                                                                               Constants.icon_tool_height),
                                                              Strings.menu_item_save)
        self._tools.append(save_tool)

        self._toolbar.AddSeparator()

        undo_tool: wx.ToolBarToolBase = self._toolbar.AddTool(wx.ID_UNDO, Strings.menu_item_undo,
                                                              self._scale_icon('undo.svg',
                                                                               Constants.icon_tool_width,
                                                                               Constants.icon_tool_height),
                                                              Strings.menu_item_undo)
        self._tools.append(undo_tool)

        redo_tool: wx.ToolBarToolBase = self._toolbar.AddTool(wx.ID_REDO, Strings.menu_item_redo,
                                                              self._scale_icon('redo.svg',
                                                                               Constants.icon_tool_width,
                                                                               Constants.icon_tool_height),
                                                              Strings.menu_item_redo)
        self._tools.append(redo_tool)

        self._toolbar.AddSeparator()

        bold_tool: wx.ToolBarToolBase = self._toolbar.AddTool(wx.ID_BOLD, Strings.menu_item_bold,
                                                              self._scale_icon('bold.svg', Constants.icon_tool_width,
                                                                               Constants.icon_tool_height),
                                                              Strings.menu_item_bold)
        self._tools.append(bold_tool)

        italic_tool: wx.ToolBarToolBase = self._toolbar.AddTool(wx.ID_ITALIC, Strings.menu_item_italic,
                                                                self._scale_icon('italic.svg',
                                                                                 Constants.icon_tool_width,
                                                                                 Constants.icon_tool_height),
                                                                Strings.menu_item_italic)
        self._tools.append(italic_tool)

        self._toolbar.AddSeparator()

        colorize_tool: wx.ToolBarToolBase = self._toolbar.AddCheckTool(toolId=wx.ID_APPLY,
                                                                       label=Strings.menu_item_italic,
                                                                       bitmap1=self._scale_icon('colorize.svg',
                                                                                                Constants.icon_tool_width,
                                                                                                Constants.icon_tool_height),
                                                                       shortHelp=Strings.menu_item_colorize)
        self._tools.append(colorize_tool)

        tests_tool: wx.ToolBarToolBase = self._toolbar.AddTool(self._id_tests, Strings.menu_item_tests,
                                                               self._scale_icon('tests.svg', Constants.icon_tool_width,
                                                                                Constants.icon_tool_height),
                                                               Strings.menu_item_tests_hint)
        self._tools.append(tests_tool)

        log_tool: wx.ToolBarToolBase = self._toolbar.AddCheckTool(toolId=wx.ID_UP,
                                                                  label=Strings.menu_item_log_open,
                                                                  bitmap1=self._scale_icon('up.svg',
                                                                                           Constants.icon_tool_width,
                                                                                           Constants.icon_tool_height),
                                                                  shortHelp=Strings.menu_item_log_hint)
        self._tools.append(log_tool)

        clear_yellow_lines: wx.ToolBarToolBase = self._toolbar.AddTool(self._id_clear_yellow_marks,
                                                                       Strings.menu_item_clear_yellow_marks,
                                                                       self._scale_icon('yellow.svg',
                                                                                        Constants.icon_tool_width,
                                                                                        Constants.icon_tool_height),
                                                                       Strings.menu_item_clear_yellow_marks_hint)
        self._tools.append(clear_yellow_lines)

        mark_tool: wx.ToolBarToolBase = self._toolbar.AddTool(wx.ID_ADD, Strings.menu_item_mark,
                                                              self._scale_icon('mark.svg', Constants.icon_tool_width,
                                                                               Constants.icon_tool_height),
                                                              Strings.menu_item_mark_hint)
        self._tools.append(mark_tool)

        self._coloring_spinner = wx.ActivityIndicator(self._toolbar, wx.ID_ANY, size=wx.Size(10, 10))
        self._toolbar.AddControl(self._coloring_spinner, "")

        self._toolbar.AddSeparator()

        notes_tool: wx.ToolBarToolBase = self._toolbar.AddTool(wx.ID_CONTEXT_HELP, Strings.menu_item_notes,
                                                               self._scale_icon('notes.svg', Constants.icon_tool_width,
                                                                                Constants.icon_tool_height),
                                                               Strings.menu_item_notes_hint)
        self._tools.append(notes_tool)

        self._notes_indicator = wx.StaticText(self._toolbar, -1, '')
        assert self._notes_indicator is not None
        self._notes_indicator.SetForegroundColour(wx.RED)
        self._toolbar.AddControl(self._notes_indicator)

        self.Bind(wx.EVT_MENU, self._apply_indicators_handler, colorize_tool)

        self._toolbar.Realize()

    @staticmethod
    def _scale_icon(name: str, width: int, height: int) -> wx.Bitmap:
        """
        Helper method to prepare icons for toolbar.
        :param name: Icon file name in Resources.
        :param width: Desired icon width.
        :param height: Desired icon height.
        :return: The icon bitmap
        """
        resource_path = Fetch.get_resource_path(name)
        svg_image = SVGimage.CreateFromFile(resource_path)
        return svg_image.ConvertToScaledBitmap(wx.Size(width, height))

    def _init_status_bar(self) -> None:
        """
        Set up status bar for the frame.
        :return: None
        """
        # Create a status bar with 3 fields
        self._status_bar = self.CreateStatusBar(Constants.status_places)
        assert self._status_bar is not None
        self._status_bar.SetStatusWidths(Constants.status_proportions)
        # Initialize status bar
        self._set_status_text('', 0)
        self._set_status_text('', 1)
        self._set_status_text('', 2)

    def _init_main_layout(self):
        """
        Main layout initialization.
        :return:
        """
        self._splitter = wx.SplitterWindow(self, style=wx.SP_LIVE_UPDATE)
        assert self._splitter is not None

        top_panel = wx.Panel(self._splitter)
        bottom_panel = wx.Panel(self._splitter)
        self._splitter.SplitHorizontally(top_panel, bottom_panel)
        self._splitter.SetMinimumPaneSize(Constants.min_chat_height)
        self._splitter.SetSashPosition(self.GetSize().height)
        self._splitter.SetSashGravity(0.5)

        coloring_repetitions_box = wx.StaticBoxSizer(wx.HORIZONTAL, top_panel, Strings.label_coloring_box_rep)
        font = coloring_repetitions_box.GetStaticBox().GetFont()
        font.SetPointSize(Constants.static_box_font_size)
        coloring_repetitions_box.GetStaticBox().SetFont(font)

        coloring_len_min_box = wx.StaticBoxSizer(wx.HORIZONTAL, top_panel, Strings.label_coloring_box_min_len)
        font = coloring_len_min_box.GetStaticBox().GetFont()
        font.SetPointSize(Constants.static_box_font_size)
        coloring_len_min_box.GetStaticBox().SetFont(font)

        coloring_len_max_box = wx.StaticBoxSizer(wx.HORIZONTAL, top_panel, Strings.label_coloring_box_max_len)
        font = coloring_len_max_box.GetStaticBox().GetFont()
        font.SetPointSize(Constants.static_box_font_size)
        coloring_len_max_box.GetStaticBox().SetFont(font)

        line_distance_box = wx.StaticBoxSizer(wx.HORIZONTAL, top_panel, Strings.label_line_distance)
        font = line_distance_box.GetStaticBox().GetFont()
        font.SetPointSize(Constants.static_box_font_size)
        line_distance_box.GetStaticBox().SetFont(font)

        search_box = wx.StaticBoxSizer(wx.HORIZONTAL, top_panel, Strings.label_search_box)
        search_box.SetMinSize(width=350, height=-1)
        font = search_box.GetStaticBox().GetFont()
        font.SetPointSize(Constants.static_box_font_size)
        search_box.GetStaticBox().SetFont(font)

        panel_box = wx.StaticBoxSizer(wx.HORIZONTAL, top_panel, Strings.label_side_panel)
        panel_box.SetMinSize(width=350, height=-1)
        font = panel_box.GetStaticBox().GetFont()
        font.SetPointSize(Constants.static_box_font_size)
        panel_box.GetStaticBox().SetFont(font)

        self._repetition_selector = wx.SpinCtrl(coloring_repetitions_box.GetStaticBox(), id=wx.ID_ANY,
                                                value=str(Constants.config_min_repetitions_default),
                                                style=wx.SP_ARROW_KEYS,
                                                size=wx.Size(120, -1),
                                                min=Constants.config_min_repetitions,
                                                max=Constants.config_max_repetitions,
                                                initial=Constants.config_min_repetitions_default)

        self._min_repeated_word_length_selector = wx.SpinCtrl(coloring_len_min_box.GetStaticBox(), id=wx.ID_ANY,
                                                              value=str(Constants.config_min_repetitions_default),
                                                              style=wx.SP_ARROW_KEYS,
                                                              size=wx.Size(120, -1),
                                                              min=Constants.config_min_len,
                                                              max=Constants.config_max_len,
                                                              initial=Constants.config_min_len_default)

        self._max_repeated_word_length_selector = wx.SpinCtrl(coloring_len_max_box.GetStaticBox(), id=wx.ID_ANY,
                                                              value=str(Constants.config_max_len),
                                                              style=wx.SP_ARROW_KEYS,
                                                              size=wx.Size(120, -1),
                                                              min=Constants.config_min_len,
                                                              max=Constants.config_max_len,
                                                              initial=Constants.config_max_len)

        self._line_distance_selector = wx.SpinCtrl(line_distance_box.GetStaticBox(), id=wx.ID_ANY,
                                                   value=str(Constants.config_line_distance_default),
                                                   style=wx.SP_ARROW_KEYS,
                                                   size=wx.Size(120, -1),
                                                   min=Constants.config_line_distance_min,
                                                   max=Constants.config_line_distance_max,
                                                   initial=Constants.config_line_distance_default)

        self._search_text_field = wx.TextCtrl(search_box.GetStaticBox(), style=wx.TE_PROCESS_ENTER)
        self._search_button_up = wx.BitmapButton(search_box.GetStaticBox(), -1,
                                                 wx.BitmapBundle(wx.ArtProvider.GetBitmap(wx.ART_GO_UP)))
        self._search_button_down = wx.BitmapButton(search_box.GetStaticBox(), -1,
                                                   wx.BitmapBundle(wx.ArtProvider.GetBitmap(wx.ART_GO_DOWN)))
        self._search_button_cancel = wx.BitmapButton(search_box.GetStaticBox(), -1,
                                                     wx.BitmapBundle(wx.ArtProvider.GetBitmap(wx.ART_CLOSE)))
        # add search cancel button
        self._search_case = wx.CheckBox(search_box.GetStaticBox(), -1, label=Strings.label_case)
        self._search_results = wx.StaticText(search_box.GetStaticBox(), -1,
                                             label=Strings.label_search_results.format(0, 0))
        self._panel_sort_a_z = wx.CheckBox(panel_box.GetStaticBox(), -1, label=Strings.label_sorting)

        self._main_text_field = stc.StyledTextCtrl(top_panel, style=wx.TE_MULTILINE)
        assert self._main_text_field is not None

        self._main_text_field.SetLexer(wx.stc.STC_LEX_NULL)
        self._main_text_field.SetWrapMode(1)
        self._main_text_field.SetCodePage(wx.stc.STC_CP_UTF8)
        self._main_text_field.SetMarginType(1, wx.stc.STC_MARGIN_NUMBER)
        self._main_text_field.SetMarginMask(1, 0)
        self._main_text_field.SetMarginWidth(1, 30)

        self._input_text_field = wx.TextCtrl(bottom_panel, style=wx.TE_PROCESS_ENTER)
        self._log_text_field = wx.TextCtrl(bottom_panel, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH)
        assert self._log_text_field is not None
        small_font = wx.Font(10, wx.FONTFAMILY_DEFAULT, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL, False)
        self._log_text_field.SetFont(small_font)

        self._ai_spinner = wx.ActivityIndicator(bottom_panel, wx.ID_ANY, size=wx.Size(20, 20))

        # Initialize word list:
        self._side_word_border_sizer = wx.StaticBoxSizer(wx.VERTICAL, self, Strings.label_words.format('0'))
        assert self._side_word_border_sizer is not None
        self._side_word_list = SidePanel(self._side_word_border_sizer.GetStaticBox())
        self._unselect_words = wx.Button(self, self._id_unselect_all_list, Strings.label_unselect_all_words,
                                         size=wx.Size(110, 20))
        self._auto_select_words = wx.Button(self, self._id_auto_select_list, Strings.label_auto_select_words,
                                            size=wx.Size(110, 20))
        assert self._side_word_list is not None
        button_sizer = wx.BoxSizer(wx.HORIZONTAL)
        assert self._unselect_words is not None
        assert self._auto_select_words is not None
        font = self._side_word_border_sizer.GetStaticBox().GetFont()
        font.SetPointSize(Constants.static_box_font_size)
        self._side_word_border_sizer.GetStaticBox().SetFont(font)
        self._side_word_border_sizer.Add(self._side_word_list, 1, wx.EXPAND)
        button_sizer.Add(self._unselect_words, 1, wx.EXPAND | wx.RIGHT, border=Constants.default_border)
        button_sizer.Add(self._auto_select_words, 1, wx.EXPAND)
        self._side_word_border_sizer.Add(button_sizer)

        # Initialize search shortcut into accelerator table
        new_id = wx.NewId()
        self.Bind(wx.EVT_MENU, self._focus_to_search_handler, id=new_id)
        accel_tbl = wx.AcceleratorTable([(wx.ACCEL_CTRL, ord('F'), new_id)])
        self.SetAcceleratorTable(accel_tbl)

        assert self._main_text_field is not None
        assert self._repetition_selector is not None
        assert self._min_repeated_word_length_selector is not None
        assert self._max_repeated_word_length_selector is not None
        assert self._line_distance_selector is not None
        assert self._search_text_field is not None
        assert self._search_button_up is not None
        assert self._search_button_down is not None
        assert self._search_button_cancel is not None
        assert self._search_results is not None
        assert self._input_text_field is not None
        assert self._ai_spinner is not None
        assert self._search_case is not None
        assert self._panel_sort_a_z is not None

        # Main text area context menu.
        self._main_text_field.UsePopUp(stc.STC_POPUP_NEVER)

        self.Bind(stc.EVT_STC_MODIFIED, self.on_modified_handler)
        self.Bind(wx.EVT_CLOSE, self._on_exit_handler)

        self.Bind(wx.EVT_SPINCTRL, self._handle_indicator_limits_selector_handler, self._repetition_selector)
        self.Bind(wx.EVT_SPINCTRL, self._handle_indicator_limits_selector_handler,
                  self._min_repeated_word_length_selector)
        self.Bind(wx.EVT_SPINCTRL, self._handle_indicator_limits_selector_handler,
                  self._max_repeated_word_length_selector)

        self.Bind(EVT_CHECKBOX_CHANGED, self._word_list_handler)

        self.Bind(wx.EVT_BUTTON, self._search_up_handler, self._search_button_up)
        self.Bind(wx.EVT_BUTTON, self._search_down_handler, self._search_button_down)
        self.Bind(wx.EVT_BUTTON, self._search_cancel_handler, self._search_button_cancel)

        self.Bind(wx.EVT_BUTTON, self._list_buttons_handler, self._unselect_words)
        self.Bind(wx.EVT_BUTTON, self._list_buttons_handler, self._auto_select_words)

        self.Bind(wx.EVT_TEXT, self._search_handler, self._search_text_field)
        self.Bind(wx.EVT_TEXT_ENTER, self._search_enter_handler, self._search_text_field)

        self.Bind(wx.EVT_CONTEXT_MENU, self._on_main_text_right_click, self._main_text_field)
        self.Bind(wx.EVT_MENU, lambda _on_copy: self._main_text_field.Copy(), id=wx.ID_COPY)
        self.Bind(wx.EVT_MENU, lambda _on_paste: self._main_text_field.Paste(), id=wx.ID_PASTE)
        self.Bind(wx.EVT_MENU, lambda _on_select_all: self._main_text_field.SelectAll(),
                  id=wx.ID_SELECTALL)

        self.Bind(stc.EVT_STC_CLIPBOARD_PASTE, self._paste_handler, self._main_text_field)
        self._main_text_field.Bind(wx.EVT_MIDDLE_UP, self._middle_click_paste_handler)

        self.Bind(wx.EVT_TEXT_ENTER, self._llm_input_field_send_handler, self._input_text_field)
        self._input_text_field.Bind(wx.EVT_KEY_DOWN, self._llm_input_field_key_handler)

        self.Bind(wx.EVT_CHECKBOX, self._sort_order_handler, self._panel_sort_a_z)
        self.Bind(wx.EVT_CHECKBOX, self._search_handler, self._search_case)

        # Mark current line on keys and mouse.
        self._main_text_field.Bind(stc.EVT_STC_UPDATEUI, self._main_text_field_key_handler)

        # Assemble
        main_horizontal_box = wx.BoxSizer(wx.HORIZONTAL)
        toolbar_horizontal_box = wx.BoxSizer(wx.HORIZONTAL)

        coloring_repetitions_box.Add(self._repetition_selector, 0, wx.LEFT, Constants.default_border)
        coloring_len_min_box.Add(self._min_repeated_word_length_selector, 0, wx.LEFT,
                                 Constants.default_border)
        coloring_len_max_box.Add(self._max_repeated_word_length_selector, 0, wx.LEFT, Constants.default_border)

        line_distance_box.Add(self._line_distance_selector, 0, wx.LEFT, Constants.default_border)

        search_box.Add(self._search_case, 0, wx.LEFT | wx.CENTER, Constants.default_border)
        search_box.Add(self._search_text_field, 0, wx.LEFT, Constants.default_border)
        search_box.Add(self._search_button_cancel, 0, wx.LEFT | wx.CENTER, Constants.default_border)
        search_box.Add(self._search_button_up, 0, wx.LEFT | wx.CENTER, Constants.default_border)
        search_box.Add(self._search_button_down, 0, wx.LEFT | wx.CENTER, Constants.default_border)
        search_box.Add(self._search_results, 0, wx.LEFT | wx.CENTER, Constants.default_border)
        panel_box.Add(self._panel_sort_a_z, 0, wx.LEFT | wx.CENTER, Constants.default_border)

        toolbar_horizontal_box.Add(coloring_repetitions_box, 0, Constants.default_border)
        toolbar_horizontal_box.Add(coloring_len_min_box, 0, wx.LEFT, Constants.default_border)
        toolbar_horizontal_box.Add(coloring_len_max_box, 0, wx.LEFT, Constants.default_border)
        toolbar_horizontal_box.Add(line_distance_box, 0, wx.LEFT, Constants.default_border)
        toolbar_horizontal_box.Add(search_box, 1, wx.LEFT, Constants.default_border)
        toolbar_horizontal_box.Add(panel_box, 1, wx.LEFT | wx.EXPAND, Constants.default_border)

        top_panel_sizer = wx.BoxSizer(wx.VERTICAL)
        bottom_panel_sizer = wx.BoxSizer(wx.VERTICAL)
        input_sizer = wx.BoxSizer(wx.HORIZONTAL)

        top_panel.SetSizer(top_panel_sizer)
        bottom_panel.SetSizer(bottom_panel_sizer)

        main_horizontal_box.Add(self._splitter, 1, wx.EXPAND | wx.LEFT, Constants.default_border)

        top_panel_sizer.Add(toolbar_horizontal_box, 0, wx.EXPAND)
        top_panel_sizer.Add(self._main_text_field, 4, wx.EXPAND, Constants.default_border)

        bottom_panel_sizer.Add(self._log_text_field, 1, wx.EXPAND)
        input_sizer.Add(self._input_text_field, 1, wx.EXPAND | wx.BOTTOM | wx.TOP, Constants.default_border)
        input_sizer.Add(self._ai_spinner, 0, wx.EXPAND)
        bottom_panel_sizer.Add(input_sizer, 0, wx.EXPAND)

        main_horizontal_box.Add(self._side_word_border_sizer, 0, wx.EXPAND | wx.BOTTOM | wx.RIGHT | wx.LEFT,
                                Constants.default_border)

        self.SetSizer(main_horizontal_box)

    def _init_styles(self) -> None:
        """
        Init default stc styles.
        :return: None
        """
        # TODO list buttons are misaligned???
        assert self._main_text_field is not None
        self._main_text_field.StyleSetFaceName(stc.STC_STYLE_DEFAULT, "Courier New")
        self._main_text_field.StyleSetSize(stc.STC_STYLE_DEFAULT, 12)
        self._main_text_field.StyleSetForeground(stc.STC_STYLE_DEFAULT, wx.Colour(0, 0, 0))
        self._main_text_field.StyleSetBackground(stc.STC_STYLE_DEFAULT, wx.Colour(255, 255, 255))
        self._main_text_field.StyleSetBold(stc.STC_STYLE_DEFAULT, False)
        self._main_text_field.StyleSetItalic(stc.STC_STYLE_DEFAULT, False)

        # Apply style.
        self._main_text_field.StyleClearAll()

        self._main_text_field.StyleSetSpec(1, Constants.style_bold)
        self._main_text_field.StyleSetSpec(2, Constants.style_italic)
        self._main_text_field.StyleSetSpec(3, Constants.style_bold_italic)

        # Indicators can be 0 - 31 = 32 total indicators.
        indicator_number = 0
        alpha = {1: 60, 2: 150}
        colors = {
            1: wx.Colour(255, 0, 0),  # Red
            2: wx.Colour(0, 0, 255),  # Blue
            3: wx.Colour(0, 128, 0),  # Green
            4: wx.Colour(255, 127, 0),  # Orange
            5: wx.Colour(128, 0, 128),  # Purple
            6: wx.Colour(139, 69, 19),  # Brown
            7: wx.Colour(255, 0, 255),  # Magenta
            8: wx.Colour(0, 128, 128),  # Teal
            9: wx.Colour(93, 89, 94),
            10: wx.Colour(50, 84, 54),
            11: wx.Colour(0, 239, 247),
        }
        for a, a_val in alpha.items():
            for c, c_val in colors.items():
                if (a, c) in [(1, 10)]:
                    # Skip combinations that are not distinct enough.
                    continue
                self._main_text_field.IndicatorSetStyle(indicator_number, wx.stc.STC_INDIC_FULLBOX)
                self._main_text_field.IndicatorSetForeground(indicator_number, c_val)
                self._main_text_field.IndicatorSetAlpha(indicator_number, a_val)
                self._main_text_field.IndicatorSetOutlineAlpha(indicator_number, a_val)
                indicator_number += 1
        for c, c_val in colors.items():
            if c in (9, 10):
                continue
            # Possibly wx.stc.STC_INDIC_COMPOSITIONTHICK
            self._main_text_field.IndicatorSetStyle(indicator_number, wx.stc.STC_INDIC_TEXTFORE)
            self._main_text_field.IndicatorSetForeground(indicator_number, c_val)
            self._main_text_field.IndicatorSetAlpha(indicator_number, 255)
            self._main_text_field.IndicatorSetOutlineAlpha(indicator_number, 255)
            indicator_number += 1

        # We have indicators 0-29 and can have 0-31, add two thick underlines
        self._main_text_field.IndicatorSetStyle(indicator_number, wx.stc.STC_INDIC_COMPOSITIONTHICK)
        self._main_text_field.IndicatorSetForeground(indicator_number, wx.Colour(255, 0, 0))
        self._main_text_field.IndicatorSetAlpha(indicator_number, 255)
        self._main_text_field.IndicatorSetOutlineAlpha(indicator_number, 255)
        indicator_number += 1
        self._main_text_field.IndicatorSetStyle(indicator_number, wx.stc.STC_INDIC_COMPOSITIONTHICK)
        self._main_text_field.IndicatorSetForeground(indicator_number, wx.Colour(0, 255, 0))
        self._main_text_field.IndicatorSetAlpha(indicator_number, 255)
        self._main_text_field.IndicatorSetOutlineAlpha(indicator_number, 255)
        self._available_indicators = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22,
                                      23, 24, 25, 26, 27, 28, 29, 30, 31}
        # Line markers
        self._main_text_field.MarkerDefine(self._marker_current_line, stc.STC_MARK_BACKGROUND,
                                           background=Constants.color_grey_light)
        self._main_text_field.MarkerDefine(self._marker_red_line, stc.STC_MARK_BACKGROUND, background="RED")
        self._main_text_field.MarkerDefine(self._marker_yellow_line, stc.STC_MARK_BACKGROUND, background="YELLOW")

    # Handlers ---------------------------------------------------------------------------------------------------------
    def _on_main_text_right_click(self, event: wx.ContextMenuEvent) -> None:
        """
        Create anc display the context pop up menu.
        :param event: Unused.
        :return: None
        """
        assert self._main_text_field is not None
        assert self._current_document is not None
        assert self._side_word_list is not None
        assert self._toolbar is not None

        self._main_text_field.TargetFromSelection()
        self._highlight_current_line()

        if self._main_text_field.GetSelectionEmpty():
            # Select the word under the cursor.
            pos = self._main_text_field.ScreenToClient(wx.GetMousePosition())
            text_pos = self._main_text_field.PositionFromPoint(pos)
            word_start = self._main_text_field.WordStartPosition(text_pos, True)
            word_end = self._main_text_field.WordEndPosition(text_pos, True)
            self._main_text_field.SetSelection(word_start, word_end)

        menu = wx.Menu()
        menu.AppendSeparator()
        mark_line = menu.Append(wx.ID_ADD, Strings.menu_item_toggle_mark)
        self.Bind(wx.EVT_MENU, self._mark_line_red_handler, id=wx.ID_ADD)
        menu.AppendSeparator()
        undo_item = menu.Append(wx.ID_UNDO, Strings.menu_item_undo)
        redo_item = menu.Append(wx.ID_REDO, Strings.menu_item_redo)
        menu.AppendSeparator()
        copy_item = menu.Append(wx.ID_COPY, Strings.menu_item_copy)
        paste_item = menu.Append(wx.ID_PASTE, Strings.menu_item_paste)
        menu.Append(wx.ID_SELECTALL, Strings.menu_item_select_all)
        menu.AppendSeparator()

        ignore_item = menu.Append(self._id_add_ignore, Strings.menu_item_add_ignored)
        self.Bind(wx.EVT_MENU, self._on_context_menu_text_handler, id=self._id_add_ignore)
        ignore_del_item = menu.Append(self._id_del_ignore, Strings.menu_item_del_ignored)
        self.Bind(wx.EVT_MENU, self._on_context_menu_text_handler, id=self._id_del_ignore)

        menu.AppendSeparator()

        name_item = menu.Append(self._id_add_names, Strings.menu_item_add_name)
        self.Bind(wx.EVT_MENU, self._on_context_menu_text_handler, id=self._id_add_names)
        name_del_item = menu.Append(self._id_del_names, Strings.menu_item_del_name)
        self.Bind(wx.EVT_MENU, self._on_context_menu_text_handler, id=self._id_del_names)

        menu.AppendSeparator()

        limits_item = menu.Append(self._id_limits, Strings.menu_item_limits)
        self.Bind(wx.EVT_MENU, self._on_context_menu_text_handler, id=self._id_limits)

        enable = False
        if len(self._main_text_field.GetSelectedText()):
            # Enable the copy to prompt item if anything is selected.
            menu.Append(self._id_llm_copy, Strings.menu_item_copy_llm)
            self.Bind(wx.EVT_MENU, self._on_context_menu_text_handler, id=self._id_llm_copy)

            enable = True
            # Enable menu items if one word is selected without word separators
            for ch in "., ;":
                if ch in self._main_text_field.GetSelectedText().strip().lower():
                    enable = False
                    break

        selection = self._sanitized_selection()
        if enable:
            submenu = wx.Menu()
            if selection:
                synonyms = self._current_document.find_synonyms(selection)
                self._id_synonym_ids.clear()
                for synonym in synonyms:
                    new_id = wx.NewId()
                    self._id_synonym_ids.append(new_id)
                    submenu_item = wx.MenuItem(menu, new_id, synonym)
                    submenu.Append(submenu_item)
                    self.Bind(wx.EVT_MENU, self._on_context_menu_text_handler)
                if synonyms:
                    menu.AppendSubMenu(submenu, Strings.menu_item_synonym)
                else:
                    # Append a fake disabled synonym button.
                    menu.Append(wx.ID_ANY, Strings.menu_item_synonym).Enable(False)

                menu.Append(self._id_llm_synonym, Strings.menu_item_synonym_llm)
                self.Bind(wx.EVT_MENU, self._on_context_menu_text_handler, id=self._id_llm_synonym)

                colorize_tool: ToolBarToolBase = self._toolbar.FindById(wx.ID_APPLY)
                if colorize_tool.IsToggled():
                    if selection in self._fitting_words:
                        panel: ListItemPanel = self._fitting_words[selection]
                        if panel.get_word_instance().has_indicator():
                            menu.Prepend(self._id_unmark, Strings.menu_item_toggle_word.format('Uncheck'))
                            self.Bind(wx.EVT_MENU, self._on_context_menu_text_handler, id=self._id_unmark)
                        else:
                            if len(self._available_indicators) > 0:
                                menu.Prepend(self._id_mark, Strings.menu_item_toggle_word.format('Check'))
                                self.Bind(wx.EVT_MENU, self._on_context_menu_text_handler, id=self._id_mark)
                            else:
                                menu.Prepend(self._id_mark, Strings.menu_item_depleted_indicators).Enable(False)
                    else:
                        menu.Prepend(self._id_mark, Strings.menu_item_word_unlisted).Enable(False)
                try:
                    info_string = Strings.label_repetitions.format(self._word_counts[selection.encode('utf-8')])
                    if selection in self._current_document.get_ignored_words():
                        info_string += ', Ignored'
                    menu.Prepend(self._id_info, info_string).Enable(False)
                except KeyError as _:
                    menu.Prepend(self._id_info, Strings.status_calculating).Enable(False)

        if selection in self._current_document.get_ignored_words() and self._side_word_list.IsEnabled():
            ignore_del_item.Enable(True)
            ignore_item.Enable(False)
        else:
            ignore_del_item.Enable(False)
            ignore_item.Enable(True)

        if selection in self._current_document.get_names() and self._side_word_list.IsEnabled():
            name_del_item.Enable(True)
            name_item.Enable(False)
        else:
            name_del_item.Enable(False)
            name_item.Enable(True)

        copy_item.Enable(enable)
        limits_item.Enable(self._side_word_list.IsEnabled())

        undo_item.Enable(self._main_text_field.CanUndo())
        redo_item.Enable(self._main_text_field.CanRedo())
        paste_item.Enable(self._main_text_field.CanPaste())

        self.PopupMenu(menu)
        menu.Destroy()

    def _middle_click_paste_handler(self, event: MouseEvent) -> None:
        """
        Handle and sanitize Linux middle click paste.
        :param event:
        :return: None
        """
        assert self._main_text_field is not None

        clip = wx.Clipboard.Get()
        if not clip:
            # Pasting wrong characters could break the document, deny middle click paste to be safe.
            return

        # Switch clipboard to primary selection and back up previous state.
        was_primary = clip.IsUsingPrimarySelection()
        clip.UsePrimarySelection(True)
        text = ""
        try:
            if clip.Open():
                data = wx.TextDataObject()
                if clip.GetData(data):
                    text = data.GetText()
                clip.Close()
        finally:
            clip.UsePrimarySelection(was_primary)
        if not text:
            return
        # Move caret to the click position and paste there.
        pos = self._main_text_field.PositionFromPoint(event.GetPosition())
        if pos != stc.STC_INVALID_POSITION:
            self._main_text_field.GotoPos(pos)
        else:
            return
        self._main_text_field.BeginUndoAction()
        try:
            self._main_text_field.ReplaceSelection(text.translate(Constants.invisible_chars))
        finally:
            self._main_text_field.EndUndoAction()

    @staticmethod
    def _paste_handler(event: stc.StyledTextEvent) -> None:
        """
        Handle text pasted into the main text area. Remove invisible characters that break the control.
        :param event: Used to get the text.
        :return: None
        """
        event.SetString(event.GetText().translate(Constants.invisible_chars))
        event.Skip()

    def _on_context_menu_text_handler(self, event: wx.CommandEvent) -> None:
        """
        Handle clicks on the text area context menu buttons.
        :param event: Used to get ID to distinguish button.
        :return: None
        """
        assert self._main_text_field is not None
        assert self._current_document is not None
        assert self._min_repeated_word_length_selector is not None
        assert self._max_repeated_word_length_selector is not None
        assert self._input_text_field is not None

        event_id = event.GetId()
        selection = self._sanitized_selection()
        if selection:
            if event_id == self._id_add_ignore:
                words = self._current_document.get_ignored_words()
                if selection not in words:
                    words.add(selection)
                    self._set_status_text(
                        Strings.status_ignored.format(len(self._current_document.get_ignored_words())), 2)
                    self._current_document.set_modified(True)
                    self._apply_indicators_handler(event)
                    self.post_message(Strings.msg_added_ignored.format(selection), Constants.msg_info)
            elif event_id == self._id_del_ignore:
                words = self._current_document.get_ignored_words()
                try:
                    words.remove(selection)
                except KeyError as _:
                    # If word is not in ignored, do not do anything.
                    return
                self._set_status_text(Strings.status_ignored.format(len(self._current_document.get_ignored_words())), 2)
                self._current_document.set_modified(True)
                self._apply_indicators_handler(event)
                self.post_message(Strings.msg_removed_ignored.format(selection), Constants.msg_info)
            elif event_id == self._id_add_names:
                words = self._current_document.get_names()
                if selection not in words:
                    words.add(selection)
                    self._current_document.set_modified(True)
                    self.post_message(Strings.msg_added_names.format(selection), Constants.msg_info)
            elif event_id == self._id_del_names:
                words = self._current_document.get_names()
                try:
                    words.remove(selection)
                except KeyError as _:
                    return
                self._current_document.set_modified(True)
                self.post_message(Strings.msg_removed_names.format(selection), Constants.msg_info)
            elif event_id in self._id_synonym_ids:
                # Replace with synonym.
                item_id = event.GetId()
                menu = event.GetEventObject()
                menu: wx.Menu
                menu_item = menu.FindItemById(item_id)
                item_text = menu_item.GetItemLabelText()
                self._main_text_field.ReplaceSelection(item_text)
            elif event_id == self._id_limits:
                self._max_repeated_word_length_selector.SetValue(len(selection))
                self._min_repeated_word_length_selector.SetValue(len(selection))
                self._handle_indicator_limits_selector_handler(event)
            elif event_id == self._id_llm_synonym:
                self._input_text_field.SetValue(Strings.llm_ask_synonym.format(selection))
                self._llm_input_field_send_handler(event)
            elif event_id == self._id_llm_copy:
                self._input_text_field.AppendText(self._main_text_field.GetSelectedText())
                self._input_text_field.SetFocus()
                self._input_text_field.SelectNone()
            elif event_id == self._id_mark:
                panel: ListItemPanel = self._fitting_words[selection]
                panel.set_checked(True)
                self._word_list_handler(dv.DataViewEvent())
            elif event_id == self._id_unmark:
                panel: ListItemPanel = self._fitting_words[selection]
                panel.set_checked(False)
                self._word_list_handler(dv.DataViewEvent())

    def _focus_to_search_handler(self, event: wx.CommandEvent) -> None:
        """
        Handles Ctrl+F shortcut to set focus into the search box.
        :param event: Not used
        :return: None
        """
        assert self._search_text_field is not None
        self._search_text_field.SetFocus()

    def _reset_limits_handler(self, event: wx.CommandEvent) -> None:
        """
        Reset the spinner controls to default values.
        :param event: Passed along
        :return: None
        """
        assert self._repetition_selector is not None
        assert self._min_repeated_word_length_selector is not None
        assert self._max_repeated_word_length_selector is not None

        self._repetition_selector.SetValue(Constants.config_min_repetitions_default)
        self._min_repeated_word_length_selector.SetValue(Constants.config_min_len_default)
        self._max_repeated_word_length_selector.SetValue(Constants.config_max_len)
        self._apply_indicators_handler(event)

    def _search_handler(self, event: wx.CommandEvent) -> None:
        """
        Search field handler.
        :param event: Not used
        :return: None
        """
        assert self._search_text_field is not None
        assert self._search_results is not None
        assert self._main_text_field is not None
        assert self._search_case is not None

        flags = 0
        if self._search_case.GetValue():
            flags |= stc.STC_FIND_MATCHCASE

        text = self._search_text_field.GetValue()
        if text:
            last_found_pos = 0
            found_word = (0, 0)
            self._found_words.clear()
            self._found_last_index = 0
            # The counter is used to show which occurrence is selected in text. If it was 0, it would count 0-3 not 1-4.
            counter = 1
            while found_word != (-1, -1):
                found_word = self._main_text_field.FindText(last_found_pos, self._main_text_field.GetTextLength(),
                                                            text, flags=flags)
                if found_word != (-1, -1):
                    self._found_words.append((found_word, counter))
                    counter += 1
                last_found_pos = found_word[1]
            self._search_results.SetLabel(
                Strings.label_search_results.format(1 if self._found_words else 0, len(self._found_words)))
            if self._found_words:
                self._main_text_field.SetSelection(self._found_words[0][0][0], self._found_words[0][0][1])
                self._main_text_field.VerticalCentreCaret()
        else:
            self._cancel_search()

    def _search_enter_handler(self, event: wx.CommandEvent) -> None:
        """
        Handle the Enter key behavior of searching and cycle through results.
        :param event: Used to detect direction.
        :return: None
        """

        def mark_text():
            """
            Select the found text in the text field and move the caret.
            :return:
            """
            assert self._main_text_field is not None
            assert self._search_results is not None

            self._main_text_field.SetSelection(self._found_words[self._found_last_index][0][0],
                                               self._found_words[self._found_last_index][0][1])
            self._main_text_field.VerticalCentreCaret()
            self._search_results.SetLabel(Strings.label_search_results.
            format(
                self._found_words[self._found_last_index][1] if self._found_words else 0,
                len(self._found_words)))

        try:
            if self._found_words:
                if event.GetString() == 'up':
                    self._found_last_index -= 1
                else:
                    self._found_last_index += 1
                mark_text()
            else:
                # Restart search when the text was edited.
                self._search_handler(event)
        except IndexError as _:
            if event.GetString() == 'up':
                self._found_last_index = len(self._found_words)
            else:
                self._found_last_index = 0
            mark_text()

    def _search_up_handler(self, event: wx.CommandEvent) -> None:
        """
        Search button up handler.
        :param event: Used to set direction.
        :return: None
        """
        event.SetString('up')
        self._search_enter_handler(event)

    def _search_down_handler(self, event: wx.CommandEvent) -> None:
        """
        Search button down handler.
        :param event: Not used.
        :return: None
        """
        self._search_enter_handler(event)

    def _search_cancel_handler(self, event: wx.CommandEvent) -> None:
        """
        Search button cancel handler.
        :param event: Not used.
        :return: None
        """
        self._cancel_search()

    def _undo_handler(self, event: wx.CommandEvent) -> None:
        """
        Undo last change.
        :param event: Not used.
        :return: None
        """
        assert self._main_text_field is not None
        self._main_text_field.Undo()
        self._main_text_field.Refresh()

    def _redo_handler(self, event: wx.CommandEvent) -> None:
        """
        Redo last change.
        :param event: Not used.
        :return: None
        """
        assert self._main_text_field is not None
        self._main_text_field.Redo()
        self._main_text_field.Refresh()

    def _edit_words_handler(self, event: wx.CommandEvent) -> None:
        """
        Open a dialog for word list editing.
        :param event: Used to open the correct dialog.
        :return: None
        """
        assert self._current_document is not None
        button_id = event.GetId()
        dialog = None
        if button_id == self._id_ignored:
            dialog = WordListEditDialog(self, Strings.menu_item_edit_words_ignored_hint, self._current_document)
        elif button_id == self._id_names:
            dialog = WordListEditDialog(self, Strings.menu_item_edit_words_names_hint, self._current_document)
        elif button_id == self._id_edit_synonyms:
            dialog = WordListEditDialog(self, Strings.menu_item_edit_words_synonyms_hint, self._current_document)
        if dialog:
            dialog.ShowModal()
        self._set_status_text(Strings.status_ignored.format(len(self._current_document.get_ignored_words())), 2)
        if self._current_document.is_modified():
            self._set_title_modified()

    def _llm_input_field_key_handler(self, event: wx.KeyEvent) -> None:
        """
        Scroll through llm chat input history.
        :param event: Not used.
        :return: None
        """
        assert self._input_text_field is not None
        key = event.GetKeyCode()
        if key == wx.WXK_UP:
            if self._llm_history:
                self._input_text_field.SetValue(self._llm_history[self._llm_history_index])
                if self._llm_history_index > 0:
                    self._llm_history_index -= 1
        elif key == wx.WXK_DOWN:
            if self._llm_history:
                self._input_text_field.SetValue(self._llm_history[self._llm_history_index])
                if self._llm_history_index < Constants.llm_history_size - 1:
                    self._llm_history_index += 1
        else:
            # Reset on any other key press.
            self._llm_history_index = Constants.llm_history_size - 1
            event.Skip()

    def _llm_input_field_send_handler(self, event: wx.CommandEvent) -> None:
        """
        Send message to LLM.
        :param event: Not used.
        :return: None
        """
        assert self._input_text_field is not None
        assert self._ai_spinner is not None

        user_prompt = self._input_text_field.GetValue()

        if user_prompt.strip():
            if self._llm_thread is None or not self._llm_thread.is_alive():
                self.post_message(user_prompt, Constants.msg_query)
                self._llm_history.append(user_prompt)
                if len(self._llm_history) > Constants.llm_history_size:
                    self._llm_history.pop(0)
                self._ai_spinner.Start()
                self._llm_thread = LLMThread(self,
                                             user_prompt,
                                             self._config.get_llm_system_prompt(),
                                             self._config.get_llm_url(),
                                             self._config.get_llm_tokens(),
                                             self._config.get_llm_responses(),
                                             self._config.get_llm_frequency_p(),
                                             self._config.get_llm_presence_p(),
                                             self._config.get_llm_temperature(),
                                             self._config.get_llm_verbosity()[1])
                self._input_text_field.Clear()

    def _llm_config_handler(self, event: wx.CommandEvent) -> None:
        """
        Open a dialog for LLM configuration.
        :param event: Not used.
        :return: None
        """
        dialog = LLMConfigDialog(self, self._config)
        dialog.ShowModal()
        self.post_message(Strings.msg_llm_connection_config.format(self._config.get_llm_url()),
                          Constants.msg_info)
        self._test_llm_connection()

    def _notes_open_handler(self, event: wx.CommandEvent) -> None:
        """
        Open a notes edit dialog.
        :param event: Not used.
        :return: None
        """
        if self._current_document and not self._notes_open:
            self._notes_open = True
            self._notes_dialog = NotesEditorDialog(self, self._current_document)
            assert self._notes_dialog is not None
            self._notes_dialog.Show()

    def _update_notes_indicator(self) -> None:
        """
        Update the notes indicator in the toolbar.
        :return: None
        """
        assert self._current_document is not None
        assert self._notes_indicator is not None

        notes = self._current_document.get_notes()
        if notes:
            self._notes_indicator.SetLabelText(Strings.label_notes_exist.format(len(notes.splitlines())))
        else:
            self._notes_indicator.SetLabelText('')

    def _notes_closed_handler(self, event: wx.CommandEvent) -> None:
        """
        Process the notes dialog closing.
        :param event: Not used.
        :return: None
        """
        self._notes_open = False
        self._update_notes_indicator()

    def _notes_changed_handler(self, event: wx.CommandEvent) -> None:
        """
        Process the notes changing in the dialog.
        :param event: Not used.
        :return: None
        """
        assert self._current_document is not None

        self._current_document.set_modified(True)
        self._set_title_modified()
        self._update_notes_indicator()

    def _llm_test_handler(self, event: wx.CommandEvent) -> None:
        """
        Try connecting to the LLM and print into log.
        :param event: Not used.
        :return: None
        """
        self._test_llm_connection()

    def _new_file_handler(self, event: wx.CommandEvent) -> None:
        """
        Create a new empty file.
        :param event: Not used.
        :return: None
        """
        if self._current_document:
            self._emergency_save()

        location = self._open_save_dialog()
        if location:
            # Replace the current document with a new one.
            self._clear_editor()
            if not location.endswith(".html"):
                location = f"{location}.html"
            shutil.copy(Path(Fetch.get_resource_path('template.html')), location)
            self._load_document(Path(location))

    def _info_word_counts_handler(self, event: wx.CommandEvent) -> None:
        """
        Show a dialog with information about word counts.
        :param event: Not used.
        :return: None
        """
        assert self._current_document is not None
        WordInfoDialog(self, self._word_counts, self._lines_by_word)

    def _log_handler(self, event: wx.CommandEvent) -> None:
        """
        Show log by moving the divider up.
        :param event: Not used.
        :return: None
        """
        self.move_log()

    def _open_file_handler(self, event: wx.CommandEvent) -> None:
        """
        Open existing file for editing.
        :param event: Not used
        :return: None
        """
        if self._current_document:
            self._emergency_save()

        dialog = wx.FileDialog(self, Strings.dialog_open, "", "", Constants.html_wildcard,
                               wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)
        result = dialog.ShowModal()
        if result == wx.ID_OK:
            self._clear_editor()
            self._load_document(Path(dialog.GetPath()))

    def _apply_indicators_handler(self, event: wx.CommandEvent) -> None:
        """
        Apply word repetition indicators into text.
        :param event: Not used
        :return: None
        """
        assert self._main_text_field is not None
        assert self._side_word_list is not None
        assert self._toolbar is not None
        assert self._current_document is not None
        assert self._side_word_border_sizer is not None
        assert self._coloring_spinner is not None

        colorize_tool: ToolBarToolBase = self._toolbar.FindById(wx.ID_APPLY)
        if colorize_tool.IsToggled():
            self._coloring_spinner.Start()

        if not self._selected_words and self._coloring_tool_off:
            self._side_word_list.clear_list()

        if not colorize_tool.IsToggled():
            # Clear if we are turning the tool off. Disable limit controls.
            for indicator in range(32):
                self._main_text_field.SetIndicatorCurrent(indicator)
                self._main_text_field.IndicatorClearRange(0, self._main_text_field.GetTextLength())
            self._main_text_field.Refresh()
            self._side_word_list.clear_list()
            self._enable_indicator_controls(False)
            self._side_word_border_sizer.GetStaticBox().SetLabel(Strings.label_words.format('0'))
            # Clear indicator status.
            self._set_status_text('', 3)
            self._coloring_tool_off = True
        else:
            # Apply indicators using previous data that is calculated on text change in background.
            # Give the button 250ms to display state change.
            wx.CallLater(250, self._apply_indicators)

    def _handle_indicator_limits_selector_handler(self, event: wx.CommandEvent) -> None:
        """
        Handle changes to word repetition spin ctrls.
        :param event: Not used.
        :return: None
        """
        assert self._toolbar is not None

        colorize_tool: ToolBarToolBase = self._toolbar.FindById(wx.ID_APPLY)
        if colorize_tool.IsToggled():
            self._apply_indicators()

    def _receive_word_data_callback(self, plain_words: Dict[bytes, int],
                                    spans_by_word: defaultdict[bytes, List[Tuple[int, int]]],
                                    lines_by_word: defaultdict[bytes, List[int]],
                                    updated_words: List[bytes]) -> None:
        """
        Process callback to receive repeated word indicator calculation results from a process.
        :param plain_words: Dictionary of words as bytes and the amount of each word.
        :param spans_by_word: Dictionary of words as bytes and a list of regex matches where the word is.
        :param lines_by_word: Unused. Dictionary of words as bytes and a list of lines where the word is.
        :param updated_words: List of words that should currently be in the side list.
        :return: None
        """
        assert self._toolbar is not None
        assert self._coloring_spinner is not None
        assert self._side_word_list is not None
        assert self._toolbar is not None
        assert self._repetition_selector is not None
        assert self._min_repeated_word_length_selector is not None
        assert self._max_repeated_word_length_selector is not None

        self._word_counts = plain_words
        self._spans_by_word = spans_by_word
        self._lines_by_word = lines_by_word
        self._list_words = updated_words

        # Enable the coloring tool once we have data to show.
        self._toolbar.EnableTool(wx.ID_APPLY, True)
        self._side_word_list.Enable()

        for item in self._menu_items:
            item: wx.MenuItem
            if item.GetId() == wx.ID_RESET or item.GetId() == self._id_ignored:
                item.Enable(True)

        colorize_tool: ToolBarToolBase = self._toolbar.FindById(wx.ID_APPLY)
        if colorize_tool.IsToggled():
            # Runs when text is changed and the tool is already active.
            self._apply_indicators()
        self._coloring_spinner.Stop()

    def _word_list_handler(self, event: dv.DataViewEvent) -> None:
        """
        Handle checkboxes in the side word list.
        This even fires after the checkbox has been changed.
        :param event: Not used
        :return: None
        """
        assert self._side_word_list is not None
        assert self._main_text_field is not None
        assert self._current_document is not None

        self._selected_words.clear()
        for item in self._side_word_list.GetChildren():
            # Assign indicators to selected words.
            item: ListItemPanel
            if item.is_checked():
                self._selected_words.append(item.get_word_instance().get_word())
                if not item.get_word_instance().has_indicator():
                    if len(self._available_indicators) > 0:
                        indicator = self._available_indicators.pop()
                        item.get_word_instance().set_indicator(indicator,
                                                               self._main_text_field.IndicatorGetForeground(indicator),
                                                               self._main_text_field.IndicatorGetAlpha(indicator))
                    else:
                        item.get_word_instance().clear_indicator()
            else:
                self._return_indicator_to_magazine(item)
        self._set_title_modified()
        self._current_document.set_modified(True)
        self._apply_indicators()

    def _return_indicator_to_magazine(self, item: ListItemPanel) -> None:
        """
        Return unused indicator to the available indicators.
        :param item: ListItemPanel
        :return: None
        """
        indicator = item.get_word_instance().get_indicator()[0]
        item.get_word_instance().clear_indicator()
        if indicator > -1:
            self._available_indicators.add(indicator)

    def _unselect_all_list(self) -> None:
        """
        Unselect all selected word list items.
        :return: None
        """
        assert self._side_word_list is not None
        assert self._current_document is not None

        self._selected_words.clear()
        self._set_title_modified()
        self._current_document.set_modified(True)
        for item in self._side_word_list.GetChildren():
            item: ListItemPanel
            item.set_checked(False)
            self._return_indicator_to_magazine(item)

    def _list_buttons_handler(self, event: wx.CommandEvent) -> None:
        """
        List selection buttons handler.
        :param event: Used to get button id.
        :return: None
        """
        assert self._side_word_list is not None
        assert self._main_text_field is not None
        assert self._current_document is not None

        if event.GetId() == self._id_unselect_all_list and self._selected_words:
            self._unselect_all_list()
            # Clear if we are turning the tool off. Disable limit controls.
            for indicator in range(32):
                self._main_text_field.SetIndicatorCurrent(indicator)
                self._main_text_field.IndicatorClearRange(0, self._main_text_field.GetTextLength())
        else:
            # Using the auto select button. Deselect all first, then restart the tool from scratch.
            self._unselect_all_list()
            self._last_selected_words = False
            self._coloring_tool_off = True
        self._apply_indicators()

    def _sort_order_handler(self, event: wx.CommandEvent) -> None:
        """
        Handle clicks for the side panel sorting order.
        :param event: Not used.
        :return: None
        """
        assert self._panel_sort_a_z is not None
        self._apply_indicators()

    def _apply_indicators(self) -> None:
        """
        Apply indicators once the process calculations are made.
        :return: None
        """
        assert self._current_document is not None
        assert self._side_word_list is not None
        assert self._repetition_selector is not None
        assert self._min_repeated_word_length_selector is not None
        assert self._max_repeated_word_length_selector is not None
        assert self._main_text_field is not None
        assert self._coloring_spinner is not None
        assert self._side_word_border_sizer is not None
        assert self._panel_sort_a_z is not None

        # Update or create word panels according to all words in the document.
        # This can not be done in a thread because it is calling a gui method and will segfault.
        # Word counts - Dictionary of words as bytes and the amount of each word.
        # Spans by word - Dictionary of words as bytes and a list of regex matches where the word is.
        if len(self._word_data) != len(self._list_words):
            words_to_remove = [w for w in self._word_data if w not in self._list_words]
            for w in words_to_remove:
                panel = self._word_data.pop(w)
                self._side_word_list.del_item(panel)
                if w.decode('utf-8') in self._selected_words:
                    self._selected_words.remove(w.decode('utf-8'))
        for word, count in self._word_counts.items():
            word: bytes
            spans: List[Tuple[int, int]] = self._spans_by_word[word]
            panel = self._word_data.get(word)
            if panel is None:
                new_panel = self._side_word_list.add_hidden_item(Word(word.decode('utf-8'), spans, count))
                self._word_data[word] = new_panel
            else:
                word_container = panel.get_word_instance()
                word_container.set_spans(spans)
                word_container.set_count(count)
            self._list_words.append(word)

        repetition_limit = self._repetition_selector.GetValue()
        length_min_limit = self._min_repeated_word_length_selector.GetValue()
        length_max_limit = self._max_repeated_word_length_selector.GetValue()

        # Filter the words that fit the marking criteria to a new list and work on that.
        self._fitting_words.clear()
        for panel in self._word_data.values():
            panel: ListItemPanel
            word_instance: Word = panel.get_word_instance()
            word: str = word_instance.get_word()
            w_count = word_instance.get_count()
            if w_count >= repetition_limit and length_min_limit <= len(word) <= length_max_limit:
                if word not in self._current_document.get_ignored_words():
                    if word in self._selected_words:
                        panel.set_checked(True)
                    self._fitting_words[word] = panel
                else:
                    # Return ignored word's indicator.
                    self._return_indicator_to_magazine(panel)
                    panel.set_checked(False)
                    if word in self._selected_words:
                        self._selected_words.remove(word)
            else:
                # Return indicator to magazine, reset word to unselected if it does not fit filters.
                self._return_indicator_to_magazine(panel)
                panel.set_checked(False)
                if word in self._selected_words:
                    self._selected_words.remove(word)

        # Assign indicators to filtered words.
        # The tool is running for the first time, assign indicators to everything top down.
        # Sort the words from the highest number of repetitions down.
        # Reruns when autoselect button is used in the list.
        saved_selection: Set[str] = self._current_document.get_checked_words()
        if self._coloring_tool_off and not self._last_selected_words:
            for w in sorted(list(self._fitting_words.values()), reverse=True):
                w: ListItemPanel
                word_instance: Word = w.get_word_instance()
                if not word_instance.has_indicator():
                    if len(self._available_indicators) > 0:
                        if saved_selection:
                            if word_instance.get_word() not in saved_selection:
                                # Restore only saved selected words. Skip words not in saved selection.
                                continue
                        # Without saved selection just assign indicators to as much as possible top down.
                        indicator = self._available_indicators.pop()
                        word_instance.set_indicator(indicator,
                                                    self._main_text_field.IndicatorGetForeground(indicator),
                                                    self._main_text_field.IndicatorGetAlpha(indicator))
                        self._selected_words.append(word_instance.get_word())
                        self._last_selected_words = True
                        w.set_checked(True)
            if saved_selection:
                # Destroy saved checked words after first use. And only trigger exit save if no selected words have been
                # saved in the document before.
                self._current_document.clear_checked_words()
            else:
                self._current_document.set_checked_words(set())

        # Fill/Update word list.
        self._side_word_list.clear_list()
        # Fill only once when the tool runs the first time.
        self._side_word_list.add_items(list(self._fitting_words.values()),
                                       alphabetical=self._panel_sort_a_z.GetValue())
        self._coloring_tool_off = False
        if self._available_indicators:
            # We have some spare indicators, enable all checkboxes.
            for item in self._side_word_list.GetChildren():
                item: ListItemPanel
                if not item.is_enabled():
                    item.set_enabled(True)
        else:
            # Disable extra checkboxes.
            for item in self._side_word_list.GetChildren():
                item: ListItemPanel
                has_indicator = item.get_word_instance().has_indicator()
                item.set_enabled(has_indicator)

        self._side_word_border_sizer.GetStaticBox().SetLabel(Strings.label_words.format(len(self._fitting_words)))
        self._display_indicators()
        self._main_text_field.Refresh()
        self._update_indicator_count()
        self._enable_indicator_controls(True)
        self._coloring_spinner.Stop()

    def _display_indicators(self) -> None:
        """
        Display indicators in visible line range.
        :return: None
        """
        assert self._main_text_field is not None

        # Display indicators.
        visible_start, visible_end = self._clear_visible_range_indicators()
        for w in self._fitting_words.values():
            w: ListItemPanel
            word_instance = w.get_word_instance()
            if word_instance.has_indicator() and w.is_checked():
                indicator = word_instance.get_indicator()[0]
                locations = word_instance.get_spans()
                for word_span in locations:
                    word_span: re.Match
                    if visible_start <= word_span[0] <= visible_end:
                        # Only apply indicator if the word starts inside the visible text on screen
                        self._main_text_field.SetIndicatorCurrent(indicator)
                        self._main_text_field.IndicatorFillRange(word_span[0],
                                                                 word_span[1] - word_span[0])

    def _clear_visible_range_indicators(self) -> tuple[int, int]:
        """
        Clear all indicators in the range of lines the user can see.
        :return: (visible_start, visible_end) as character positions in the window.
        """
        assert self._main_text_field is not None

        # Translate display lines to document lines
        first_display_line = self._main_text_field.DocLineFromVisible(self._main_text_field.GetFirstVisibleLine())
        last_display_line = self._main_text_field.DocLineFromVisible(self._main_text_field.GetFirstVisibleLine() +
                                                                     self._main_text_field.LinesOnScreen())
        visible_start_pos = self._main_text_field.PositionFromLine(first_display_line)
        visible_end_pos = self._main_text_field.GetLineEndPosition(last_display_line)

        # Clear indicators in visible range (0-31 -> 32 indicators)
        clear_length = visible_end_pos - visible_start_pos
        for indicator in range(32):
            self._main_text_field.SetIndicatorCurrent(indicator)
            self._main_text_field.IndicatorClearRange(visible_start_pos, clear_length)
        return visible_start_pos, visible_end_pos

    def _main_text_field_key_handler(self, event: stc.StyledTextEvent) -> None:
        """
        Mark current line with highlight on any keypress. And display markers.
        :param event: Not used.
        :return: None
        """
        assert self._toolbar is not None

        self._highlight_current_line()
        event.Skip()

        # Check bitmask to do indicator redrawing only when scrolling.
        updated = event.GetUpdated()
        if updated & stc.STC_UPDATE_V_SCROLL:
            colorize_tool: ToolBarToolBase = self._toolbar.FindById(wx.ID_APPLY)
            if self._current_document and self._word_counts and colorize_tool.IsToggled():
                self._display_indicators()

    def _on_escape(self, event: wx.CommandEvent) -> None:
        """
        Handle the escape button and return focus to the main text field.
        :param event: Not used.
        :return:
        """
        assert self._main_text_field is not None
        assert self._search_text_field is not None
        assert self._search_results is not None

        if self._search_text_field.HasFocus():
            self._cancel_search()
        self._main_text_field.SetFocus()

    def _on_idle_timer_handler(self, event: wx.CommandEvent) -> None:
        """
        Idle timer handler. Runs after last edit and starts coloring recalculation.
        :param event: Not used.
        :return: None
        """
        assert self._current_document is not None
        assert self._main_text_field is not None
        assert self._toolbar is not None

        # Recalculate the coloring data if the process is not running already.
        if self._current_document:
            if self._ready:
                if self._word_data_process is None or not self._word_data_process.is_alive():
                    self._word_data_process = WordDataProcess(self._list_words, self._main_text_field.GetText(),
                                                              self._process_result_queue)

    def _on_autosave_timer_handler(self, event: wx.CommandEvent) -> None:
        """
        Auto save timer handler.
        :param event: Not used.
        :return: None
        """
        assert self._current_document is not None

        if self._current_document.is_modified():
            self._save_document(save_as=False, tests=False)

    def _make_bold_handler(self, event: wx.CommandEvent) -> None:
        """
        Change text to bold.
        :param event: Not used.
        :return: None
        """
        assert self._main_text_field is not None

        start_pos = self._main_text_field.GetSelectionStart()
        style = self._main_text_field.GetStyleAt(start_pos)
        if style == Constants.style_map[Constants.style_bold]:
            self._apply_style_with_undo(start_pos, len(self._main_text_field.GetSelectedText()),
                                        Constants.style_map[Constants.style_default])
        elif style == Constants.style_map[Constants.style_italic]:
            self._apply_style_with_undo(start_pos, len(self._main_text_field.GetSelectedText()),
                                        Constants.style_map[Constants.style_bold_italic])
        elif style == Constants.style_map[Constants.style_bold_italic]:
            self._apply_style_with_undo(start_pos, len(self._main_text_field.GetSelectedText()),
                                        Constants.style_map[Constants.style_italic])
        else:
            self._apply_style_with_undo(start_pos, len(self._main_text_field.GetSelectedText()),
                                        Constants.style_map[Constants.style_bold])

    def _make_italic_handler(self, event: wx.CommandEvent) -> None:
        """
        Change text to italic.
        :param event: Not used.
        :return: None
        """
        assert self._main_text_field is not None

        start_pos = self._main_text_field.GetSelectionStart()
        style = self._main_text_field.GetStyleAt(start_pos)
        if style == Constants.style_map[Constants.style_italic]:
            self._apply_style_with_undo(start_pos, len(self._main_text_field.GetSelectedText()),
                                        Constants.style_map[Constants.style_default])
        elif style == Constants.style_map[Constants.style_bold]:
            self._apply_style_with_undo(start_pos, len(self._main_text_field.GetSelectedText()),
                                        Constants.style_map[Constants.style_bold_italic])
        elif style == Constants.style_map[Constants.style_bold_italic]:
            self._apply_style_with_undo(start_pos, len(self._main_text_field.GetSelectedText()),
                                        Constants.style_map[Constants.style_bold])
        else:
            self._apply_style_with_undo(start_pos, len(self._main_text_field.GetSelectedText()),
                                        Constants.style_map[Constants.style_italic])

    def on_modified_handler(self, event: wx._stc.StyledTextEvent) -> None:
        """
        Catches modifications and handles custom undo/redo events.
        :param event: Used to get modification data.
        :return: None
        """
        assert self._main_text_field is not None
        assert self._toolbar is not None
        assert self._coloring_spinner is not None
        assert self._repetition_selector is not None
        assert self._max_repeated_word_length_selector is not None
        assert self._min_repeated_word_length_selector is not None
        assert self._side_word_list is not None

        if not self._ready:
            return

        # The even contains a bit mask of what happened, we need to compare it with &.
        mod_type: int = event.GetModificationType()
        if mod_type & stc.STC_MOD_CHANGEMARKER:
            # Do not run for highlighting.
            return

        if mod_type & stc.STC_MOD_CHANGEINDICATOR:
            # Do not run for word marking with colors.
            return

        # Disable indicators because recalculation is needed.
        self._coloring_spinner.Start()
        self._toolbar.EnableTool(wx.ID_APPLY, False)
        self._side_word_list.Disable()
        self._enable_indicator_controls(False)
        for item in self._menu_items:
            item: wx.MenuItem
            if item.GetId() == wx.ID_RESET or item.GetId() == self._id_ignored:
                item.Enable(False)

        self._found_last_index = 0
        self._found_words.clear()

        if self._current_document:
            self._current_document.set_modified(True)

        self._set_title_modified()

        if mod_type & stc.STC_MOD_CONTAINER:
            token = event.GetToken()
            # action: {'start': 1576, 'length': 3, 'old_styles': [1, 1, 1], 'new_style_id': 3}
            action = self._style_history.get(token)
            if not action:
                return

            action: Dict
            start = action['start']
            length = action['length']
            if mod_type & stc.STC_PERFORMED_UNDO:
                for i, old_style_byte in enumerate(action['old_styles']):
                    self._main_text_field.StartStyling(start + i)
                    self._main_text_field.SetStyling(1, old_style_byte)
            elif mod_type & stc.STC_PERFORMED_REDO:
                self._main_text_field.StartStyling(start)
                self._main_text_field.SetStyling(length, action['new_style_id'])

        # Restart word marking idle timer.
        self._idle_timer.Start(Constants.idle_timer_delay, oneShot=True)

        # Restart auto save timer.
        self._autosave_timer.Start(Constants.autosave_timer_delay, oneShot=True)
        self._update_line_number_column_width()

    def _clear_styles_handler(self, event: wx.CommandEvent) -> None:
        """
        Change text to default style.
        :param event: Not used.
        :return: None
        """
        assert self._main_text_field is not None

        start_pos = self._main_text_field.GetSelectionStart()
        self._main_text_field.StartStyling(start_pos)
        self._main_text_field.SetStyling(len(self._main_text_field.GetSelectedText()),
                                         Constants.style_map[Constants.style_default])

    def _save_file_handler(self, event: wx.CommandEvent) -> None:
        """
        Save file and/or run tests.
        :param event: Used to determine if the user pressed the tests button.
        :return: None
        """
        self._save_document(save_as=False, tests=True if event.GetId() == self._id_tests else False)

    def _save_as_file_handler(self, event: wx.CommandEvent) -> None:
        """
        Save file.
        :param event: Not used
        :return: None
        """
        self._save_document(save_as=True, tests=False)

    def _quit_handler(self, event: wx.CommandEvent) -> None:
        """
        Quit the program.
        :param event: Unused
        :return: None
        """
        if self._current_document:
            self._emergency_save()
        self.Close()

    def _on_exit_handler(self, event: wx.CommandEvent) -> None:
        """
        Closing the window with X.
        :param event: Not used.
        :return: None
        """
        self._save_config()
        if self._current_document:
            self._emergency_save()
        self.Destroy()

    def _finish_processes(self) -> None:
        """
        Terminate all subprocesses.
        :return: None
        """
        for p in [self._load_file_process, self._save_file_process, self._statistics_process]:
            if p is not None:
                if p.is_alive():
                    p.terminate()
                    p.join()

        if self._llm_thread is not None:
            self._llm_thread.join()

    def _about_handler(self, event: wx.CommandEvent) -> None:
        """
        Show the About dialog.
        :param event: Not used.
        :return: None
        """
        AboutDialog(self)

    def _on_statistics_timer_handler(self, event: wx.CommandEvent) -> None:
        """
        Statistics timer handler. Runs periodically. Runs a background process that calculates text stats.
        :param event: Not used.
        :return: None
        """
        assert self._main_text_field is not None

        if self._statistics_process is None or not self._statistics_process.is_alive():
            self._statistics_process = StatisticsProcess(self._main_text_field.GetText(), self._process_result_queue)
            assert self._statistics_process is not None
            self._statistics_process.start()

    def _clear_red_marks_handler(self, event: wx.CommandEvent) -> None:
        """
        Clear red marking from all marked lines.
        :param event: Not used.
        :return: None
        """
        assert self._main_text_field is not None
        assert self._current_document is not None

        for line in list(self._marked_red_lines):
            self._main_text_field.MarkerDelete(line, self._marker_red_line)
            self._marked_red_lines.remove(line)
            self._set_title_modified()
            self._current_document.set_modified(True)

    def _clear_yellow_marks_handler(self, event: wx.CommandEvent) -> None:
        """
        Clear yellow marking from all marked lines with errors.
        :param event: Not used.
        :return: None
        """
        assert self._main_text_field is not None
        self._main_text_field.MarkerDeleteAll(self._marker_yellow_line)

    def _mark_line_red_handler(self, event: wx.CommandEvent) -> None:
        """
        Mark or unmark current line RED.
        :param event: Not used.
        :return: None
        """
        assert self._main_text_field is not None
        self._mark_line_red(self._main_text_field.LineFromPosition(self._main_text_field.GetCurrentPos()))

    # Methods---------------------------------------------------------------------------------------------------------------

    def _cancel_search(self) -> None:
        """
        Clear and cancel search box.
        :return: None
        """
        assert self._main_text_field is not None
        assert self._search_text_field is not None
        assert self._search_results is not None

        self._found_last_index = 0
        self._found_words.clear()
        self._main_text_field.SetSelection(0, 0)
        self._search_results.SetLabel(label=Strings.label_search_results.format(0, 0))
        self._search_text_field.Clear()

    def _mark_line_red(self, line: int) -> None:
        """
        Mark or unmark line RED.
        :param line: Not used.
        :return: None
        """
        assert self._main_text_field is not None
        assert self._current_document is not None

        if line in self._marked_red_lines:
            self._main_text_field.MarkerDelete(line, self._marker_red_line)
            self._marked_red_lines.remove(line)
        else:
            self._main_text_field.MarkerAdd(line, self._marker_red_line)
            self._marked_red_lines.add(line)

        if self.IsEnabled():
            # Ignore while document is loading. It will mark lines from config but those are not new edits.
            self._set_title_modified()
            self._current_document.set_modified(True)

    def _sanitized_selection(self) -> str:
        """
        Strip characters from text selection.
        :return: Stripped prepared string.
        """
        assert self._main_text_field is not None
        return self._main_text_field.GetSelectedText().strip().lower().lstrip('.').rstrip('.').lstrip(',').rstrip(',')

    def _update_line_number_column_width(self) -> None:
        """
        Make sure the line number column can show all numbers.
        :return: None
        """
        assert self._main_text_field is not None
        self._main_text_field.SetMarginWidth(1, len(str(self._main_text_field.GetNumberOfLines())) * 12)

    def _clear_editor(self) -> None:
        """
        Clear the gui to default state.
        :return: None
        """
        assert self._main_text_field is not None

        self._main_text_field.ClearAll()

    def _update_indicator_count(self) -> None:
        """
        Update how many free indicators we have in the status panel.
        :return: None
        """
        free = len(self._available_indicators)
        # 32 is our maximum number of usable indicators.
        self._set_status_text(Strings.status_indicators.format(32 - free, free), 3)

    def _apply_style_with_undo(self, start, length, new_style_id) -> None:
        """
        Applies a style to a range of text and records it in the native undo stack.
        :param start:
        :param length:
        :param new_style_id:
        :return:
        """
        assert self._main_text_field is not None

        if length <= 0:
            return
        old_styles = [self._main_text_field.GetStyleAt(start + i) for i in range(length)]
        self._action_token += 1
        token = self._action_token

        self._style_history[token] = {
            'start': start,
            'length': length,
            'old_styles': old_styles,
            'new_style_id': new_style_id
        }

        self._main_text_field.BeginUndoAction()
        self._main_text_field.StartStyling(start)
        self._main_text_field.SetStyling(length, new_style_id)
        # 0 means this action cannot be (merged) with adjacent text typing
        self._main_text_field.AddUndoAction(token, 0)
        self._main_text_field.EndUndoAction()

    def _set_status_text(self, text: str, position=0) -> None:
        """
        Set a text into a position in status bar and prepend a separator.
        :param text: Text to set.
        :param position: Where to set the text, 0 is default
        :return: None
        """
        assert self._status_bar is not None

        to_set = f'| {text}'
        self._status_bar.SetStatusText(to_set, position)

    def _on_fully_loaded(self) -> None:
        """
        Runs once the gui is loaded before document is loaded.
        :return: None
        """
        last_file = self._config.get_last_file()
        if self._show_yes_no_dialog(Strings.warn_load_last_file.format(last_file), wx.ICON_QUESTION):
            self._load_document(last_file)
        self._test_llm_connection()

    def enable_editor(self, load_only: bool) -> None:
        """
        Enable all features of the editor.
        :param load_only: Enable only the load document buttons.
        :return: None
        """
        assert self._toolbar is not None
        assert self._main_text_field is not None
        assert self._side_word_list is not None
        assert self._line_distance_selector is not None
        assert self._panel_sort_a_z is not None
        assert self._search_button_up is not None
        assert self._search_button_down is not None
        assert self._search_case is not None
        assert self._search_text_field is not None

        self.Enable()
        if load_only:
            self._panel_sort_a_z.Disable()
            self._search_button_down.Disable()
            self._search_button_up.Disable()
            self._search_case.Disable()
            self._search_text_field.Disable()
            return

        # These are enabled later when coloring calculations are done.
        self._side_word_list.Disable()
        self._enable_indicator_controls(False)

        self._main_text_field.Enable()
        self._line_distance_selector.Enable()
        for t in self._tools:
            if t.GetId() == wx.ID_APPLY:
                # Skip the coloring tool, that is enabled by its own process logic.
                continue
            self._toolbar.EnableTool(t.GetId(), True)
        for i in self._menu_items:
            if i.GetId() == wx.ID_RESET or i.GetId() == self._id_ignored:
                # These are enabled by the colorator process finishing work.
                continue
            i.Enable(True)
        self._ready = True

    def _disable_editor(self, everything=False) -> None:
        """
        Disable all features.
        :param everything: Disable every control in the window.
        :return: None
        """
        assert self._toolbar is not None
        assert self._main_text_field is not None
        assert self._side_word_list is not None
        assert self._line_distance_selector is not None

        self._ready = False
        if everything:
            self.Disable()
            for t in self._tools:
                self._toolbar.EnableTool(t.GetId(), False)
            return
        self._enable_indicator_controls(False)
        self._main_text_field.Disable()
        self._side_word_list.Disable()
        self._line_distance_selector.Disable()
        for t in self._tools:
            if t.GetId() not in [wx.ID_NEW, wx.ID_OPEN]:
                self._toolbar.EnableTool(t.GetId(), False)
        for i in self._menu_items:
            if i.GetId() not in [wx.ID_NEW, wx.ID_OPEN, wx.ID_EXIT, wx.ID_ABOUT]:
                i.Enable(False)

    def _enable_indicator_controls(self, enable: bool) -> None:
        """
        Enable/Disable controls for word marking independent of the rest of the editor.
        :param enable: True to enable, False to disable.
        :return: None
        """
        assert self._repetition_selector is not None
        assert self._min_repeated_word_length_selector is not None
        assert self._max_repeated_word_length_selector is not None
        assert self._unselect_words is not None
        assert self._auto_select_words is not None

        if enable:
            self._max_repeated_word_length_selector.Enable()
            self._min_repeated_word_length_selector.Enable()
            self._repetition_selector.Enable()
            self._unselect_words.Enable()
            self._auto_select_words.Enable()
        else:
            self._max_repeated_word_length_selector.Disable()
            self._min_repeated_word_length_selector.Disable()
            self._repetition_selector.Disable()
            self._unselect_words.Disable()
            self._auto_select_words.Disable()

    def _open_save_dialog(self) -> str:
        """
        Return path to the new file location or empty string.
        :return: Path to the new file location or empty string.
        """
        with wx.FileDialog(self, Strings.dialog_save, wildcard=Constants.html_wildcard,
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as fileDialog:
            if fileDialog.ShowModal() == wx.ID_CANCEL:
                return ""
            return fileDialog.GetPath()

    def _show_error_ok_dialog(self, error: str) -> None:
        """
        Display an error dialog with the error text. Set error state into the status bar.
        :param error: The error to display in the dialog.
        :return: None
        """
        wx.MessageBox(error, Strings.status_warning, wx.OK | wx.ICON_WARNING)
        self._set_status_text(Strings.status_warning, 1)

    def _show_yes_no_dialog(self, message: str, kind: int) -> bool:
        """
        Display a dialog with message and yes/no buttons.
        :param message: The message to display in the dialog.
        :return: User choice. True if yes.
        """
        dialog = wx.MessageDialog(self, message, Strings.status_warning, wx.YES_NO | kind)
        if dialog.ShowModal() == wx.ID_YES:
            return True
        return False

    def _text_statistics_callback(self, words: int) -> None:
        """
        Process callback for text statistics. Sets the status bar information.
        :param words: Number of words.
        :return: None
        """
        assert self._main_text_field is not None
        lines = self._main_text_field.NumberOfLines
        chars = self._main_text_field.GetTextLength()
        self._set_status_text(Strings.status_doc_info.format(lines, words, chars), 0)

    def llm_response_callback(self, reply: List[str], error: bool) -> None:
        """
        Process callback for text statistics. Sets the status bar information.
        :param reply: Reply from LLM call.
        :param error: True if error occurred.
        :return: None
        """
        assert self._ai_spinner is not None
        self._ai_spinner.Stop()
        for i, message in enumerate(reply):
            if error:
                if len(reply) > 1:
                    self.post_message(f'{i}: {message}', Constants.msg_err)
                else:
                    self.post_message(f'{message}', Constants.msg_err)
            else:
                if len(reply) > 1:
                    self.post_message(f'{i}: {message}', Constants.msg_reply)
                else:
                    self.post_message(f'{message}', Constants.msg_reply)

    def _append_styled_text(self, text: str, style: str) -> None:
        """
        Add text to text area with style.
        :param text: The text to add.
        :param style: Style name.
        :return: None
        """
        assert self._main_text_field is not None

        start_pos = self._main_text_field.GetLength()
        self._main_text_field.AppendText(text)
        self._main_text_field.StartStyling(start_pos)
        self._main_text_field.SetStyling(len(text), Constants.style_map[style])

    def _append_new_line(self) -> None:
        """
        Add new line to text area.
        :return: None
        """
        assert self._main_text_field is not None

        self._main_text_field.AppendText('\n')

    def _load_document(self, file_path: Path) -> None:
        """
        Load document into editor. Rtf can not be used by richtextctrl yet.
        :param file_path: Document path.
        :return: None
        """
        assert self._toolbar is not None
        assert self._splitter is not None
        assert self._search_text_field is not None
        assert self._side_word_list is not None

        self._waiting_dialog.Show()
        self._waiting_dialog.start(saving=False)
        self._set_status_text(Strings.status_loading, 0)
        self._disable_editor(everything=True)

        # Clear tools
        self._log_up = False
        self._toolbar.ToggleTool(wx.ID_UP, False)
        self._splitter.SetSashPosition(self.GetSize().height, True)

        self._toolbar.ToggleTool(wx.ID_APPLY, False)
        self._toolbar.Refresh()

        self._found_last_index = 0
        self._search_text_field.SetValue('')
        self._found_words.clear()

        self._side_word_list.wipe_list()
        self._selected_words.clear()
        self._coloring_tool_off = True

        # Create a new document container for the file and give it to a thread to load.
        self._current_document = Document(file_path)
        assert self._current_document is not None
        LoadFileThread(self, self._current_document)

    def _start_queue_listener(self) -> None:
        """
        Start a background process for listening for process results in the queue and reacting to them.
        :return: None
        """

        # Processes have separate memory, giving current document to a process will not reflect the changes here.
        # The process will get a copy. Changed copy must be sent back to the main thread.
        def listen():
            while True:
                # Blocks until data arrive
                process_id, payload = self._process_result_queue.get()
                if process_id == Constants.process_id_load:
                    # Payload: (Constants.process_id_load, ('<error>', document))
                    wx.CallAfter(self._load_document_callback, payload[0], payload[1])
                    if self._load_file_process is not None:
                        self._load_file_process.join()
                elif process_id == Constants.process_id_save:
                    wx.CallAfter(self._save_document_callback, payload[0], payload[1], payload[2])
                    if self._save_file_process is not None:
                        self._save_file_process.join()
                elif process_id == Constants.process_id_data:
                    wx.CallAfter(self._receive_word_data_callback, payload[0], payload[1], payload[2], payload[3])
                    if self._word_data_process is not None:
                        self._word_data_process.join()
                elif process_id == Constants.process_id_statistics:
                    wx.CallAfter(self._text_statistics_callback, payload)
                    if self._statistics_process is not None:
                        self._statistics_process.join()

        t = threading.Thread(target=listen, daemon=True)
        t.start()

    def _load_document_callback(self, exp: str, document: Document) -> None:
        """
        Process callback after loading a new document.
        :param exp: Exception in case of an error.
        :param document: Loaded document instance.
        :return: None
        """
        assert self._main_text_field is not None
        assert self._repetition_selector is not None
        assert self._min_repeated_word_length_selector is not None
        assert self._max_repeated_word_length_selector is not None
        assert self._line_distance_selector is not None
        assert self._side_word_border_sizer is not None
        assert self._coloring_spinner is not None

        if exp:
            self._show_error_ok_dialog(exp)
            self.enable_editor(load_only=True)
            self.SetTitle(Strings.err_file_format)
            return

        if not document:
            self._show_error_ok_dialog(Strings.err_loading_document)
            self.enable_editor(load_only=True)
            self.SetTitle(Strings.err_file_format)
            return

        self._current_document = document
        assert self._current_document is not None

        errors = self._current_document.get_errors()
        if errors:
            formatted = ''
            for e in errors:
                formatted += f"{e}\n"
            self._show_error_ok_dialog(Strings.warn_errors.format(formatted))
            return

        # todo spinner stops spinning at the end while loading large document 1000+ a4 pages. Text field is rendering
        # todo the text on main thread. This may be because of GIL. Can we parallelize with ProcessPoolExecutor, Threads are not good for CPU bound tasks because of GIL.
        self._main_text_field.EmptyUndoBuffer()
        self.SetTitle(Strings.app_title.format(self._current_document.get_path().name))
        self._set_status_text(self._current_document.get_path().name, 1)
        # on_modified will run while loading and erroneously set modified to True so we need to fix it.
        self._current_document.set_modified(False)
        self._set_status_text(Strings.status_ignored.format(len(self._current_document.get_ignored_words())), 2)
        self._highlight_current_line()
        for line in self._config.get_marked_lines():
            self._mark_line_red(line)
        self._main_text_field.SetFocus()
        self._waiting_dialog.Close()
        self._statistics_timer.Start(Constants.statistics_timer_delay)
        self._set_status_text(Strings.status_calculating, 0)
        self._set_status_text('', 3)
        self._side_word_border_sizer.GetStaticBox().SetLabel(Strings.label_words.format('0'))
        self.post_divider()
        self.post_message(Strings.msg_loaded.format(self._current_document.get_path()), Constants.msg_info)
        self._repetition_selector.SetValue(Constants.config_min_repetitions_default)
        self._line_distance_selector.SetValue(Constants.config_line_distance_default)
        self._min_repeated_word_length_selector.SetValue(Constants.config_min_len_default)
        self._max_repeated_word_length_selector.SetValue(Constants.config_max_len)
        self._available_indicators = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22,
                                      23, 24, 25, 26, 27, 28, 29, 30, 31}
        self._last_selected_words = False
        self.enable_editor()
        # Wait for the gui to load all and then jump to line.
        wx.CallLater(50, self._main_text_field.ShowPosition, self._config.get_last_text_position())

    def _save_config(self) -> None:
        """
        Back up application state.
        :return: None
        """
        assert self._main_text_field is not None

        try:
            if self._current_document:
                self._config.set_last_file(self._current_document.get_path())
                self._config.set_last_text_position(self._main_text_field.GetCurrentPos())
                if self._marked_red_lines:
                    self._config.set_marked_lines(self._marked_red_lines)
                else:
                    self._config.set_marked_lines({-1})

            self._config.set_position(self.GetPosition().x, self.GetPosition().y)
            self._config.set_size(self.GetSize())
            self._config.save_config()
        except (AttributeError, PermissionError) as _:
            self._show_error_ok_dialog(Strings.err_config_file)

    def _save_document(self, save_as: bool = False, tests: bool = True) -> None:
        """
        Save current file and optionally show a save as dialog.
        :param save_as: True to show dialog.
        :param tests: Run tests on document while saving.
        :return: None
        """
        assert self._current_document is not None
        assert self._main_text_field is not None
        assert self._line_distance_selector is not None

        self._set_status_text(Strings.status_saving, 0)
        self._disable_editor(everything=True)
        destination = self._current_document.get_path()
        if self._current_document.is_new() or save_as:
            destination = self._open_save_dialog()

        if destination:
            self._current_document.set_path(Path(destination))
            self._current_document.set_checked_words(set(self._selected_words))
            self._current_document.set_text_position(self._main_text_field.GetCurrentPos())
            if self._marked_red_lines:
                self._current_document.set_red_lines(self._marked_red_lines)
            else:
                self._current_document.set_red_lines({-1})
            # UTF-8 is needed because scintilla uses byte offsets for positions.
            self._save_file_process = SaveFileProcess(self._current_document, self._convert_document(),
                                                      self._main_text_field.GetText().encode('utf-8'),
                                                      self._line_distance_selector.GetValue(), tests,
                                                      self._process_result_queue)
        else:
            # Canceled dialog.
            self._set_status_text(Strings.status_not_saved.format('canceled'), 0)
            return

    def _save_document_callback(self, save_result: bool, test_results: List[Tuple], tests_run: bool) -> None:
        """
        Process callback after saving current document.
        :param save_result: True if operation was successful, tests not included.
        :param test_results: List of tuples with test results, type determined by report_... from Constants.
        :param tests_run: True if tests were executed.
        :return: None
        """
        assert self._current_document is not None
        assert self._main_text_field is not None
        assert self._coloring_spinner is not None

        if save_result:
            self._set_status_text(self._current_document.get_path().name, 1)
            self._main_text_field.SetSavePoint()
            self.SetTitle(Strings.app_title.format(self._current_document.get_path().name))
            self._current_document.set_modified(False)
            self._set_status_text(Strings.status_saved.format('Ok'), 0)
            self.post_divider()
            self.post_message(Strings.msg_saved.format(self._current_document.get_path()), Constants.msg_info)
            self._print_document_test_results(test_results)
            self.enable_editor()
        else:
            self._set_status_text(Strings.status_not_saved.format('error'), 0)
            self._show_error_ok_dialog(Strings.status_not_saved.format('error'))
            self.post_divider()
            self.post_message(Strings.msg_save_fail.format(self._current_document.get_path()), Constants.msg_err)

        self._waiting_dialog.Close()
        # Restart coloring thread to recalculate the newest data state.
        self._coloring_spinner.Start()
        self._idle_timer.Start(Constants.idle_timer_delay, oneShot=True)
        self._main_text_field.SetFocus()

    def _print_document_test_results(self, results: List[Tuple]) -> None:
        """
        Callback for document tests which prints the messages into log box and shows it.
        :param results: Dictionary of errors.
        :return: None
        """
        assert self._log_text_field is not None
        assert self._main_text_field is not None
        assert self._toolbar is not None

        # Clear log if it is too long.
        if self._log_text_field.GetNumberOfLines() > Constants.max_log_length:
            self._log_text_field.Clear()
            self.post_message(Strings.report_log_cleared, Constants.msg_info)

        counter = 0
        self._main_text_field.MarkerDeleteAll(self._marker_yellow_line)

        for report in results:
            report_type = report[0]
            if report_type == Constants.report_no_names:
                # Special no names configured message
                self.post_message(Strings.report_names_not_configured, Constants.msg_err)
            elif report_type != Constants.report_close_words:
                # (type, start position, stub, word or error)
                line = self._main_text_field.LineFromPosition(report[1]) + 1
                self._main_text_field.MarkerAdd(line - 1, self._marker_yellow_line)

                if report_type == Constants.report_name_lines:
                    self.post_message(Strings.report_name_line.format(line, report[3], report[2]), Constants.msg_warn)
                elif report_type == Constants.report_names_capitalized:
                    self.post_message(Strings.report_capital_names.format(line, report[2], report[3]),
                                      Constants.msg_warn)
                elif report_type == Constants.report_leftover:
                    self.post_message(Strings.report_leftover.format(line, report[3], report[2]), Constants.msg_warn)
                elif report_type == Constants.report_double_words:
                    self.post_message(Strings.report_doubled_words.format(line, report[3], report[2]),
                                      Constants.msg_warn)
                elif report_type == Constants.report_similar:
                    self.post_message(Strings.report_similar.format(line, report[3], report[2]),
                                      Constants.msg_warn)
            elif report_type == Constants.report_close_words:
                self.post_message(Strings.report_word_distance.format(report[1], report[2], report[3]),
                                  Constants.msg_warn)
            counter += 1

        if not results:
            self.post_message(Strings.report_ok, Constants.msg_ok)
        else:
            self._toolbar.ToggleTool(wx.ID_UP, True)
            self.move_log(up=True)
            self.post_message(Strings.report_count.format(counter), Constants.msg_info)

    def move_log(self, up: bool = False) -> None:
        """
        Move the log splitter up or down based on the state of the button.
        :param up: If true the log will move up regardless of current position.
        :return: None
        """
        assert self._splitter is not None
        assert self._log_text_field is not None

        if up:
            # Move log up, runs when saving.
            self._splitter.SetSashPosition(Constants.chat_upper_position, True)
            self._log_up = True
            self._log_text_field.ScrollLines(Constants.max_log_length)
            return

        # Runs on button.
        if self._log_up:
            # Move log down.
            self._splitter.SetSashPosition(self.GetSize().height, True)
            wx.CallLater(50, self._log_text_field.ShowPosition, self._log_text_field.GetLastPosition())
        else:
            self._splitter.SetSashPosition(10, True)
            self._log_text_field.ScrollLines(Constants.max_log_length)
        self._log_up = not self._log_up

    def post_message(self, message: str, severity: int) -> None:
        """
        Print a message into the status/log box.
        :param message: The message.
        :param severity: Style of message affecting color and warning type.
        :return: None
        """
        assert self._log_text_field is not None
        stamp = time.strftime('%H:%M')
        if severity == Constants.msg_query:
            self._log_text_field.SetForegroundColour(Constants.color_grey_dark)
            self._log_text_field.AppendText(f"{stamp} [Q]: {message}\n")
        if severity == Constants.msg_reply:
            self._log_text_field.SetForegroundColour(wx.BLACK)
            self._log_text_field.AppendText(f"{stamp} [R]: {message}\n")
        elif severity == Constants.msg_info:
            self._log_text_field.SetForegroundColour(wx.BLUE)
            self._log_text_field.AppendText(f"{stamp} [I]: {message}\n")
        elif severity == Constants.msg_warn:
            self._log_text_field.SetForegroundColour(Constants.color_orange)
            self._log_text_field.AppendText(f"{stamp} [W]: {message}\n")
        elif severity == Constants.msg_err:
            self._log_text_field.SetForegroundColour(wx.RED)
            self._log_text_field.AppendText(f"{stamp} [E]: {message}\n")
        elif severity == Constants.msg_ok:
            self._log_text_field.SetForegroundColour(Constants.color_green)
            self._log_text_field.AppendText(f"{stamp} [OK]: {message}\n")

    def post_divider(self) -> None:
        """
        Post a divider into the log field.
        :return: None
        """
        assert self._log_text_field is not None

        self._log_text_field.SetForegroundColour(wx.BLACK)
        self._log_text_field.AppendText(f"{179 * '-'}\n")

    def _set_title_modified(self) -> None:
        """
        Set the title to show modified.
        :return: None
        """
        if not self.GetTitle().startswith('*'):
            self.SetTitle(f"* {self.GetTitle()}")

    def _convert_document(self) -> List:
        """
        Extracts text and styling into the simple dictionary format.
        :return: List of tuples with style and text information.
        """
        assert self._main_text_field is not None

        converted = []

        length = self._main_text_field.GetTextLength()
        if length == 0:
            return converted

        current_style: int = self._main_text_field.GetStyleAt(0)
        chunk_start: int = 0
        for pos in range(length):
            style_at_pos = self._main_text_field.GetStyleAt(pos)

            # When the style changes, save the previous chunk.
            if style_at_pos != current_style:
                text_chunk = self._main_text_field.GetTextRange(chunk_start, pos)
                # Escape HTML characters (<, >, &, etc.)
                escaped_text = html.escape(text_chunk)

                for style, style_id in Constants.style_map.items():
                    if style_id == current_style:
                        converted.append((style, escaped_text))

                current_style = style_at_pos
                chunk_start = pos
        # Save last chunk where the style does not change.
        text_chunk = self._main_text_field.GetTextRange(chunk_start, length)
        for style, style_id in Constants.style_map.items():
            if style_id == current_style:
                converted.append((style, html.escape(text_chunk)))
        return converted

    def _emergency_save(self) -> None:
        """
        User is performing an action that could destroy the document, ask for save.
        :return: None
        """
        assert self._current_document is not None
        if self._current_document.is_modified():
            if self._show_yes_no_dialog(Strings.warn_file_not_saved.format(self._current_document.get_path().name),
                                        wx.ICON_ASTERISK):
                self._save_document()

    def _test_llm_connection(self) -> bool:
        """
        Return True if communication with the llm server is online. Print into log.
        :return: True if communication with the llm server is online.
        """
        try:
            code = requests.get("http://127.0.0.1:8080/v1/models").status_code
            if code == 200:
                self.post_message(Strings.msg_llm_connection_ok.format('OK', str(code)),
                                  Constants.msg_ok)
                return True
        except requests.exceptions.ConnectionError as _:
            code = Strings.err_connection
        self.post_message(Strings.msg_llm_connection_ok.format('ERROR', code),
                          Constants.msg_err)
        return False

    def _highlight_current_line(self) -> None:
        """
        Mark current line for visibility.
        :return: None
        """
        assert self._main_text_field is not None

        self._main_text_field.MarkerDeleteAll(self._marker_current_line)
        current_line = self._main_text_field.LineFromPosition(self._main_text_field.GetCurrentPos())
        self._main_text_field.MarkerAdd(current_line, self._marker_current_line)
