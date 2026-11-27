using System;
using System.Text;
using System.Text.RegularExpressions;

namespace Blazon.Cultist
{
    // Cultist/TMP only. Recipe refinements require situation context and are
    // deliberately refused, not guessed. Ordinary [player instructions] survive.
    public static class CardText
    {
        private static readonly Regex SpriteName = new Regex(
            @"\bname\s*=\s*(?:""([^""]+)""|'([^']+)'|([^\s>]+))", RegexOptions.IgnoreCase);
        private static readonly Regex Style = new Regex(
            @"^/?(?:b|i|u|s|alpha|color|size|font|material|link|align|cspace|mspace|voffset|indent|line-height|margin|mark|sub|sup|nobr|smallcaps|uppercase|lowercase)(?:\s|=|$)|^#[0-9a-f]{6,8}$",
            RegexOptions.IgnoreCase);
        public static bool TryClean(string source, out string text, Func<string, string> spriteLabel = null)
        {
            text = "";
            if (source == null) return true;
            if (source.Length > CultistAdapter.TextLimit) return false;
            // TextRefiner uses @...@ and aspect|text candidates. Do not leak
            // even a malformed/unterminated refinement from a modded card.
            if (source.IndexOf('@') >= 0 && source.IndexOf('|') >= 0) return false;
            var result = new StringBuilder(source.Length);
            for (int i = 0; i < source.Length; ++i)
            {
                if (source[i] != '<') { result.Append(source[i]); continue; }
                int end = source.IndexOf('>', i + 1);
                if (end < 0) { result.Append(source, i, source.Length - i); break; }
                string tag = source.Substring(i + 1, end - i - 1).Trim();
                if (tag.Equals("br", StringComparison.OrdinalIgnoreCase) || tag.Equals("br/", StringComparison.OrdinalIgnoreCase))
                    result.Append(' ');
                else if (tag.StartsWith("sprite ", StringComparison.OrdinalIgnoreCase))
                {
                    var match = SpriteName.Match(tag);
                    if (!match.Success) return false; // numeric sprites have no proven spoken label
                    string label = match.Groups[1].Success ? match.Groups[1].Value :
                        match.Groups[2].Success ? match.Groups[2].Value : match.Groups[3].Value;
                    label = spriteLabel == null ? null : spriteLabel(label);
                    if (String.IsNullOrWhiteSpace(label) || label.Length > CultistAdapter.TextLimit ||
                        label.IndexOfAny(new[] { '<', '>', '@', '|' }) >= 0) return false;
                    result.Append(' ').Append(label).Append(' ');
                }
                else if (!Style.IsMatch(tag)) return false; // unknown TMP/control syntax
                if (result.Length > CultistAdapter.TextLimit) return false;
                i = end;
            }
            text = Regex.Replace(result.ToString(), @"\s+", " ").Trim();
            return text.Length <= CultistAdapter.TextLimit;
        }
    }
}
