using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using HarmonyLib;
using Qud.UI;
using XRL.UI;
using XRL.World.Parts;

namespace Blazon
{
    /// <summary>
    /// The book reader. BookScreen (the "Book" game view) shows one page of
    /// a MarkovBook at a time - in-world books and cookbooks, village
    /// histories, but also the character's active effects
    /// (GameObject.ShowActiveEffects) and the message log's history
    /// (MessageQueue.cs:86), all through BookUI.ShowBook - and repaints
    /// the page through its private UpdateViewFromData on open and on
    /// every page turn (BookScreen.cs:293-298, :335-355). A postfix there
    /// (patched by name; the method is private) emits the page as
    /// qud.book.state - the book's title, the 1-based page, the page
    /// count, and the page text from BookPage.Lines with markup
    /// stripped. Each page is its own instance, which Sweep ends when the
    /// Book view closes. The runtime needs the book map to speak the page.
    /// </summary>
    public static class BlazonBook
    {
        public const string BookView = "Book";

        private static bool inBook;
        private static string lastKey;

        private static readonly FieldInfo CurrentPageField =
            AccessTools.Field(typeof(BookScreen), "CurrentPage");

        /// <summary>Ticker sweep: leaving the Book view ends the page.</summary>
        public static void Sweep(BlazonBridge bridge, string screen)
        {
            bool book = screen == BookView;
            if (inBook && !book)
            {
                bridge.EndBook();
                lastKey = null;
            }
            inBook = book;
        }

        /// <summary>The screen laid out its current page.</summary>
        public static void Observe(BookScreen screen)
        {
            BlazonBridge bridge = BlazonBridge.Instance;
            if (!bridge.Enabled || screen == null)
            {
                return;
            }
            string title;
            List<BookPage> pages;
            if (!Resolve(screen, out title, out pages) || pages == null || pages.Count == 0)
            {
                return;
            }
            int index = CurrentPage(screen);
            if (index < 0 || index >= pages.Count)
            {
                return;
            }
            BookPage page = pages[index];
            string body = Normalize(page == null ? "" : JoinLines(page.Lines));
            string heading = BlazonMarkup.StripLabel(title ?? "");
            if (heading.Length == 0)
            {
                heading = "Book";
            }
            if (body.Length == 0)
            {
                body = "This page is blank.";
            }
            string key = heading + "|" + index + "|" + pages.Count + "|" + body;
            if (key == lastKey)
            {
                // The same page laid out again (a resize, a redraw): not a
                // new page.
                return;
            }
            lastKey = key;
            inBook = true;
            bridge.EmitBook(heading, index + 1, pages.Count, body);
        }

        private static bool Resolve(BookScreen screen, out string title,
            out List<BookPage> pages)
        {
            title = null;
            pages = null;
            MarkovBook book = screen.Book;
            if (book != null)
            {
                title = book.Title;
                pages = book.Pages;
                return true;
            }
            string id = screen.BookID;
            if (string.IsNullOrEmpty(id))
            {
                return false;
            }
            BookInfo info;
            if (!BookUI.Books.TryGetValue(id, out info) || info == null)
            {
                return false;
            }
            title = info.Title;
            pages = info.Pages;
            return true;
        }

        private static int CurrentPage(BookScreen screen)
        {
            try
            {
                return CurrentPageField == null ? -1 : (int)CurrentPageField.GetValue(screen);
            }
            catch (Exception)
            {
                return -1;
            }
        }

        /// <summary>A stored line at least this long is a 77-column wrap
        /// and joins the next with a space; a shorter one is a deliberate
        /// break - the effects list writes an effect's name and its details
        /// on two lines - and keeps its line break. BookPage stores a
        /// deliberate break and a wrap as the same line boundary
        /// (BookPage.cs:49-58 splits on newlines and wraps at 77). Length
        /// is the only signal for distinguishing the wrapped lines from
        /// short pairs such as "Sated" and "You are well fed."
        /// Mirrored as WRAP_JOIN_LENGTH.</summary>
        public const int WrapJoinLength = 60;

        /// <summary>The page's lines as the layout stored them, each line's
        /// own trailing newline trimmed (FullText appends a second one,
        /// BookPage.cs:22-35): a long line joins the next with a space, a
        /// short one with a line break, an empty line stands as a blank
        /// line so the paragraph break survives.</summary>
        public static string JoinLines(List<string> lines)
        {
            if (lines == null)
            {
                return "";
            }
            StringBuilder joined = new StringBuilder();
            string previous = null;
            foreach (string line in lines)
            {
                string trimmed = (line ?? "").TrimEnd('\n', '\r');
                if (previous != null)
                {
                    joined.Append(previous.Length >= WrapJoinLength && trimmed.Length > 0 ? " " : "\n");
                }
                joined.Append(trimmed);
                previous = trimmed;
            }
            return joined.ToString();
        }

        /// <summary>Markup out; a line break is kept, a run of blank lines
        /// is one paragraph break, spaces collapse within a line, so a page
        /// keeps its lines and paragraphs without the layout's padding.</summary>
        public static string Normalize(string text)
        {
            string plain = BlazonMarkup.Strip(text ?? "");
            StringBuilder collapsed = new StringBuilder(plain.Length);
            int newlines = 0;
            bool pendingSpace = false;
            foreach (char c in plain)
            {
                if (c == '\n' || c == '\r')
                {
                    if (c == '\n')
                    {
                        newlines++;
                    }
                    pendingSpace = false;
                    continue;
                }
                if (char.IsWhiteSpace(c))
                {
                    pendingSpace = collapsed.Length > 0 && newlines == 0;
                    continue;
                }
                if (newlines > 0 && collapsed.Length > 0)
                {
                    collapsed.Append(newlines > 1 ? "\n\n" : "\n");
                }
                else if (pendingSpace)
                {
                    collapsed.Append(' ');
                }
                newlines = 0;
                pendingSpace = false;
                collapsed.Append(c);
            }
            return collapsed.ToString();
        }
    }

    [HarmonyPatch(typeof(BookScreen), "UpdateViewFromData")]
    public static class BlazonPatchBookPage
    {
        public static void Postfix(BookScreen __instance)
        {
            try
            {
                BlazonBook.Observe(__instance);
            }
            catch (Exception error)
            {
                BlazonBridge.CountError("BookScreen.UpdateViewFromData", error);
            }
        }
    }
}
