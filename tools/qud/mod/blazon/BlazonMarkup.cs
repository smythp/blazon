using System.Text;

namespace Blazon
{
    /// <summary>
    /// Strips Caves of Qud text markup to plain text: {{shader|...}} brace
    /// blocks (the "{{code|" prefix and the matching "}}" vanish, the payload
    /// stays), &amp;X foreground and ^X background codes (two characters each),
    /// with "&amp;&amp;" and "^^" as literal escapes. This mirrors
    /// ConsoleLib.Console.ColorUtility.GetNext (ColorUtility.cs:470), the
    /// engine of the game's own StripFormatting, so mod output matches what a
    /// sighted player reads. Kept dependency-free so the same file compiles in
    /// the game's Roslyn pass and in the standalone stripper test.
    /// </summary>
    public static class BlazonMarkup
    {
        public static string Strip(string text)
        {
            if (string.IsNullOrEmpty(text))
            {
                return "";
            }
            StringBuilder plain = new StringBuilder(text.Length);
            bool inControl = false;
            int controlDepth = 0;
            int length = text.Length;
            int last = length - 1;
            int pos = 0;
            while (pos < length)
            {
                char c = text[pos];
                if (inControl)
                {
                    if (c == '|')
                    {
                        inControl = false;
                    }
                    pos++;
                    continue;
                }
                if (pos < last)
                {
                    if (c == '{' && text[pos + 1] == '{')
                    {
                        // PopupMessage's conversation buttons encode their
                        // opening hotkey bracket in the action ("{{[W|")
                        // and their closing bracket in the payload. The UI
                        // renders both; preserve that literal bracket so
                        // StripLabel can remove the complete "[Tab] " token.
                        if (pos + 2 < length && text[pos + 2] == '[')
                        {
                            plain.Append('[');
                        }
                        inControl = true;
                        controlDepth++;
                        pos += 2;
                        continue;
                    }
                    if (controlDepth > 0 && c == '}' && text[pos + 1] == '}')
                    {
                        controlDepth--;
                        pos += 2;
                        continue;
                    }
                }
                if (pos < last && (c == '&' || c == '^'))
                {
                    char next = text[pos + 1];
                    if (next != c)
                    {
                        pos += 2;
                        continue;
                    }
                    plain.Append(c);
                    pos += 2;
                    continue;
                }
                plain.Append(c);
                pos++;
            }
            return DropDecorations(SpeakGlyphs(DecodeEntities(plain.ToString())));
        }

        /// <summary>
        /// The exact rendered conversation body, minus a line made only of
        /// dashes. WaterRitual appends "{{C|-----}}" as visual separation
        /// before its live reputation text; speech keeps that text but not
        /// the drawn rule.
        /// </summary>
        public static string NormalizeTalkBody(string text)
        {
            string plain = Strip(text).Replace("\r\n", "\n").Replace('\r', '\n');
            string[] lines = plain.Split('\n');
            StringBuilder body = new StringBuilder(plain.Length);
            for (int i = 0; i < lines.Length; i++)
            {
                if (IsDashSeparator(lines[i]))
                {
                    continue;
                }
                if (body.Length > 0)
                {
                    body.Append('\n');
                }
                body.Append(lines[i]);
            }
            return body.ToString().Trim();
        }

        private static bool IsDashSeparator(string line)
        {
            string candidate = (line ?? "").Trim();
            if (candidate.Length < 3)
            {
                return false;
            }
            for (int i = 0; i < candidate.Length; i++)
            {
                if (candidate[i] != '-')
                {
                    return false;
                }
            }
            return true;
        }

        /// <summary>
        /// Drop glyphs Qud uses only as drawn chrome, while retaining symbols
        /// that can carry meaning in prose. Sidebar.Codepage437Mapping maps
        /// raw bytes 0xb0-0xdf to the Unicode shade, box-drawing, and block
        /// ranges, and ScreenBuffer's box methods write from exactly that
        /// byte range. Qud also frames game-summary headings with CP437 omega
        /// (raw 0xea) or phi (raw 0xed). Those two are ability/Sifrah icons
        /// elsewhere, so they are removed only when the same glyph brackets a
        /// line with spaces: "ê Game summary ê". A lone or inline omega/phi
        /// remains meaningful text.
        /// </summary>
        public static string DropDecorations(string text)
        {
            if (string.IsNullOrEmpty(text))
            {
                return "";
            }

            StringBuilder withoutBoxes = new StringBuilder(text.Length);
            for (int i = 0; i < text.Length; i++)
            {
                char c = text[i];
                if (c < '\u00b0' || c > '\u00df')
                {
                    withoutBoxes.Append(c);
                }
            }

            string plain = withoutBoxes.ToString();
            StringBuilder spoken = new StringBuilder(plain.Length);
            int lineStart = 0;
            for (int i = 0; i <= plain.Length; i++)
            {
                if (i < plain.Length && plain[i] != '\n')
                {
                    continue;
                }

                int contentEnd = i;
                bool carriageReturn = contentEnd > lineStart
                    && plain[contentEnd - 1] == '\r';
                if (carriageReturn)
                {
                    contentEnd--;
                }
                AppendLineWithoutFrame(plain, lineStart, contentEnd, spoken);
                if (carriageReturn)
                {
                    spoken.Append('\r');
                }
                if (i < plain.Length)
                {
                    spoken.Append('\n');
                }
                lineStart = i + 1;
            }
            return spoken.ToString();
        }

        private static void AppendLineWithoutFrame(
            string text, int start, int end, StringBuilder output)
        {
            int first = start;
            while (first < end && char.IsWhiteSpace(text[first]))
            {
                first++;
            }
            int last = end - 1;
            while (last >= first && char.IsWhiteSpace(text[last]))
            {
                last--;
            }
            bool framed = first < last
                && IsSummaryFrame(text[first])
                && text[last] == text[first]
                && first + 1 < last
                && char.IsWhiteSpace(text[first + 1])
                && char.IsWhiteSpace(text[last - 1]);
            if (!framed)
            {
                output.Append(text, start, end - start);
                return;
            }

            output.Append(text, start, first - start);
            int bodyStart = first + 1;
            while (bodyStart < last && char.IsWhiteSpace(text[bodyStart]))
            {
                bodyStart++;
            }
            int bodyEnd = last;
            while (bodyEnd > bodyStart && char.IsWhiteSpace(text[bodyEnd - 1]))
            {
                bodyEnd--;
            }
            output.Append(text, bodyStart, bodyEnd - bodyStart);
            output.Append(text, last + 1, end - last - 1);
        }

        private static bool IsSummaryFrame(char c)
        {
            return c == '\u00ea' || c == '\u00ed';
        }

        /// <summary>
        /// The CP437 stat glyphs item names carry. Weapons (MeleeWeapon
        /// .GetSimplifiedStats, MeleeWeapon.cs:383/421) write \u001a, drawn
        /// as a right arrow, before penetration and \u0003, drawn as a
        /// heart, before damage; armor and shields (Armor.cs:512/523,
        /// Shield.cs:116-119) write \u0004, drawn as a diamond, before the
        /// armor value and \t, drawn as a hollow circle, before the dodge
        /// value. "bronze dagger \u001a5 \u00031d2" speaks as "bronze
        /// dagger, penetration 5, damage 1d2" and "leather armor \u00042 \t0"
        /// as "leather armor, armor 2, dodge 0". The chest list and underfoot
        /// announcements can both contain these glyphs.
        /// </summary>
        public static string SpeakGlyphs(string text)
        {
            if (text.IndexOf('\u001a') < 0 && text.IndexOf('\u0003') < 0
                && text.IndexOf('\u0004') < 0 && text.IndexOf('\t') < 0)
            {
                return text;
            }
            // Only a glyph immediately followed by a number (a negative
            // dodge value included) or the adaptive penetration symbol is a
            // stat (the stat writers put nothing else after them). Qud also
            // uses the heart as a favourite marker ("{{R|\u0003}} beetle
            // bisque", CookingRecipe.cs:217) and the arrow as a plain arrow
            // ("[\u001a-change slot]", SifrahGame.cs); those pass through
            // untouched, as does a tab in prose.
            StringBuilder spoken = new StringBuilder(text.Length + 16);
            for (int i = 0; i < text.Length; i++)
            {
                char c = text[i];
                string stat = StatWord(c);
                if (stat != null)
                {
                    char next = i + 1 < text.Length ? text[i + 1] : '\0';
                    char after = i + 2 < text.Length ? text[i + 2] : '\0';
                    if (char.IsDigit(next) || next == '\u00f7'
                        || (next == '-' && char.IsDigit(after)))
                    {
                        if (spoken.Length > 0 && spoken[spoken.Length - 1] == ' ')
                        {
                            spoken.Length--;
                            spoken.Append(", ");
                        }
                        spoken.Append(stat);
                        continue;
                    }
                }
                spoken.Append(c);
            }
            return spoken.ToString();
        }

        /// <summary>The word a stat glyph prefixes, or null for any other
        /// character.</summary>
        private static string StatWord(char c)
        {
            switch (c)
            {
                case '\u001a': return "penetration ";
                case '\u0003': return "damage ";
                case '\u0004': return "armor ";
                case '\t': return "dodge ";
                default: return null;
            }
        }

        /// <summary>
        /// The UI escapes literal angle brackets for TextMeshPro, as in the
        /// customize screen's "&lt;random&gt;" name. Qud carries "&amp;&amp;lt;"
        /// through its own escaping. Decode entities after stripping Qud markup
        /// so only surviving entities are spoken as their characters. Decode
        /// &amp;amp; last so "&amp;amp;lt;" becomes a literal "&amp;lt;".
        /// </summary>
        public static string DecodeEntities(string text)
        {
            if (text.IndexOf('&') < 0)
            {
                return text;
            }
            return text
                .Replace("&lt;", "<")
                .Replace("&gt;", ">")
                .Replace("&quot;", "\"")
                .Replace("&apos;", "'")
                .Replace("&#39;", "'")
                .Replace("&amp;", "&");
        }

        /// <summary>Classify an already stripped choice without replacing
        /// its text. English pronunciation belongs to the voice maps.</summary>
        public static bool IsEllipsisLabel(string label)
        {
            string plain = (label ?? "").Trim();
            return plain == "..." || plain == "…";
        }

        /// <summary>
        /// Strip plus whitespace normalization for menu labels: markup removed,
        /// a leading "[1] "-style hotkey marker dropped, surrounding whitespace
        /// (including the "\n\n" the conversation menu appends) trimmed.
        /// </summary>
        public static string StripLabel(string text)
        {
            string plain = Strip(text).Trim();
            if (plain.IndexOf('<') >= 0 && plain.IndexOf('>') >= 0)
            {
                // Placeholder labels ("<random>", "<none>", "<create new>")
                // keep their angle brackets after the entity decode; a
                // speech engine voices them or mangles the word ("non").
                // No real label carries angle brackets: TextMeshPro would
                // parse them as tags.
                plain = plain.Replace("<", "").Replace(">", "").Trim();
            }
            if (plain.Length > 2 && plain[0] == '[')
            {
                int close = plain.IndexOf(']');
                if (close > 0 && close + 1 < plain.Length && plain[close + 1] == ' ')
                {
                    plain = plain.Substring(close + 2).TrimStart();
                }
            }
            return plain;
        }

        /// <summary>
        /// A description panel's lines as sentences: markup stripped, the
        /// CP437 bullet the game prefixes each line with ("{{c|ù}} ",
        /// SubtypeEntry.cs:270) dropped, blank lines skipped, lines joined
        /// with a full stop unless they already end one. Null when nothing
        /// remains.
        /// </summary>
        public static string NormalizeDescription(string text)
        {
            if (string.IsNullOrEmpty(text))
            {
                return null;
            }
            return JoinSentences(Strip(text).Split('\n'));
        }

        /// <summary>
        /// Already-plain lines joined as sentences, the joining half of
        /// NormalizeDescription: each line trimmed and its leading bullet
        /// dropped, blank lines skipped, a full stop between lines unless the
        /// earlier one ends a sentence. No markup is stripped here, so text
        /// that was stripped once is never stripped again ("&amp;&amp;" would
        /// otherwise lose its second meaning). Null when nothing remains.
        /// </summary>
        public static string JoinSentences(System.Collections.Generic.IEnumerable<string> lines)
        {
            StringBuilder joined = new StringBuilder();
            foreach (string raw in lines)
            {
                string line = (raw ?? "").Trim()
                    .TrimStart('ù', 'ú', '•', '·').Trim();
                if (line.Length == 0)
                {
                    continue;
                }
                if (joined.Length > 0)
                {
                    char last = joined[joined.Length - 1];
                    joined.Append(last == '.' || last == '!' || last == '?' ? " " : ". ");
                }
                joined.Append(line);
            }
            return joined.Length > 0 ? joined.ToString() : null;
        }
    }
}
