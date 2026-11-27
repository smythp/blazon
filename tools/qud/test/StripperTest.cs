using System;
using Blazon;

// Checks BlazonMarkup.Strip against strings drawn from repos/qud/data and the
// game's own MarkupSmokeTest.cs. Strip mirrors ColorUtility.StripFormatting:
// brace markup, &X foreground codes and ^X background codes all removed,
// && and ^^ kept as literal escapes.
static class StripperTest
{
    static int failures;

    static void Case(string input, string expected)
    {
        string actual = BlazonMarkup.Strip(input);
        if (actual != expected)
        {
            failures++;
            Console.WriteLine($"FAIL Strip({input})");
            Console.WriteLine($"  expected: {expected}");
            Console.WriteLine($"  actual:   {actual}");
        }
    }

    static void LabelCase(string input, string expected)
    {
        string actual = BlazonMarkup.StripLabel(input);
        if (actual != expected)
        {
            failures++;
            Console.WriteLine($"FAIL StripLabel({input})");
            Console.WriteLine($"  expected: {expected}");
            Console.WriteLine($"  actual:   {actual}");
        }
    }

    static void TalkCase(string input, string expected)
    {
        string actual = BlazonMarkup.NormalizeTalkBody(input);
        if (actual != expected)
        {
            failures++;
            Console.WriteLine($"FAIL NormalizeTalkBody({input})");
            Console.WriteLine($"  expected: {expected}");
            Console.WriteLine($"  actual:   {actual}");
        }
    }

    static void EllipsisCase(string input, bool expected)
    {
        bool actual = BlazonMarkup.IsEllipsisLabel(input);
        if (actual != expected)
        {
            failures++;
            Console.WriteLine($"FAIL IsEllipsisLabel({input}): {actual}, expected {expected}");
        }
    }

    static int Main()
    {
        EllipsisCase("...", true);
        EllipsisCase("…", true);
        EllipsisCase("  ...\n", true);
        EllipsisCase(null, false);
        EllipsisCase("", false);
        EllipsisCase("Wait...", false);
        EllipsisCase("... [End]", false);
        EllipsisCase(".", false);
        EllipsisCase("..", false);
        EllipsisCase(BlazonMarkup.StripLabel("[1] {{G|...}}"), true);
        // Brace markup, from data/Base blueprints and books.
        Case("{{W|word}}", "word");
        Case("{{g|slimy}}", "slimy");
        Case("{{w|*soft hissing*}}", "*soft hissing*");
        // PopupMessage's AcceptCancelTradeButton uses "[W" as the action:
        // its opening bracket is part of the action and the closing bracket
        // part of the payload, but both are visible.
        Case("{{[W|Tab]}} {{y|Trade}}", "[Tab] Trade");
        // Nested braces, from EmbarkModules.xml and Books.xml.
        Case("{{g|crocc{{G|a}}sins}}", "croccasins");
        Case("{{Y|Issach{{r|a}}ri}}", "Issachari");
        Case("{{c|Authored by Pax Klanq, edited for clarity by {{m|Q Girl}}}}",
             "Authored by Pax Klanq, edited for clarity by Q Girl");
        // Ampersand foreground codes, from Conversations.xml and the shape
        // MessageQueue stores after Markup.Transform.
        Case("&mQ Girl", "Q Girl");
        Case("&Wbaetyl", "baetyl");
        Case("&yYou are &Cparalyzed&y.", "You are paralyzed.");
        // Caret background codes, from ObjectBlueprints/Walls.xml render strings.
        Case("^k", "");
        Case("^k^y^W^R", "");
        Case("^kblack background", "black background");
        Case("&y^ktext on black", "text on black");
        // Escapes: doubled markers are literals.
        Case("&&", "&");
        Case("^^", "^");
        Case("100 && counting", "100 & counting");
        // A trailing marker with nothing after it passes through.
        Case("AC&", "AC&");
        Case("width^", "width^");
        // Cases matching the game's MarkupSmokeTest expectations, composed:
        // Markup.Transform then full strip.
        Case("no markup", "no markup");
        Case("&ykeeps starting y", "keeps starting y");
        Case("&ysmall &gmossy&y tube", "small mossy tube");
        Case("{{|small {{g|mossy}} tube}}", "small mossy tube");
        Case("{{y|want grey {{Y|white}} grey &Kblack}}", "want grey white grey black");
        // Unterminated shader block, from MarkupSmokeTest.
        Case("{{zetachrome|&Kwant bl&Kack zeta", "want black zeta");
        // Stray braces without doubling stay literal.
        Case("a } b { c", "a } b { c");
        Case("", "");
        // TextMeshPro entities can survive Qud's own ampersand escaping,
        // as in the customize screen's "<random>" name and "<none>" pet.
        // Decode them after stripping markup. A single ampersand begins
        // a color code and is stripped as Qud would render it.
        Case("&&lt;random&&gt;", "<random>");
        Case("&&lt;none&&gt;", "<none>");
        Case("100 &&amp; counting", "100 & counting");
        Case("&&amp;lt;", "&lt;");
        Case("&&quot;quoted&&quot; &&apos;x&&apos; &&#39;y&&#39;", "\"quoted\" 'x' 'y'");
        Case("&lt;", "t;");
        // Weapon stat glyphs (MeleeWeapon.GetSimplifiedStats): the CP437
        // arrow before penetration and heart before damage, colour-wrapped
        // in the game's own markup.
        Case("bronze dagger {{c|\u001a}}5 {{r|\u0003}}1d2", "bronze dagger, penetration 5, damage 1d2");
        Case("\u001a4 \u00031d4", "penetration 4, damage 1d4");
        Case("\u001a\u00f7+2 \u00031d6", "penetration \u00f7+2, damage 1d6");
        // Armor and shields (Armor.cs:512/523, Shield.cs:116-119): diamond
        // before the armor value, hollow circle (CP437 9, a tab) before
        // dodge.
        Case("leather armor {{b|\u0004}}2 {{K|\t}}0", "leather armor, armor 2, dodge 0");
        Case("\u00043 \t-1", "armor 3, dodge -1");
        // A tab or a diamond in prose is not a stat.
        Case("column\tvalue", "column\tvalue");
        Case("{{b|\u0004}} favourite", "\u0004 favourite");
        // The same glyphs as decoration stay as they are: a favourite
        // recipe's heart (CookingRecipe.GetAnnotatedDisplayName) and the
        // Sifrah slot arrow.
        Case("{{R|\u0003}} {{W|beetle bisque}}", "\u0003 beetle bisque");
        Case(" [{{W|\u001a}}-change slot] ", " [\u001a-change slot] ");

        // XRLCore.cs:3131-3159 and 3209-3224 frame the summary's three
        // headings with CP437 omega (raw 0xea), or phi (raw 0xed) for a
        // special ending. They are ornament only in the paired line-frame
        // position. Sidebar.Codepage437Mapping names them as U+03a9/U+03c6;
        // both remain intact when used singly or inline, as do the chronology
        // bullet (raw 0xfa, U+00b7) and prose from LibraryCorpus.json.
        Case("{{C|ê}} Game summary for {{W|Yyukat}} {{C|ê}}\n\n"
             + "{{C|ê}} Chronology for {{W|Yyukat}} {{C|ê}}\n\n"
             + "{{C|ú}} On the 7th of Iyur Ut, you arrived at a salt marsh.",
             "Game summary for Yyukat\n\nChronology for Yyukat\n\n"
             + "ú On the 7th of Iyur Ut, you arrived at a salt marsh.");
        Case("{{C|í}} Final messages for {{W|Yyukat}} {{C|í}}",
             "Final messages for Yyukat");
        Case("Diamond manifolds pressurize quartz into its ê form.",
             "Diamond manifolds pressurize quartz into its ê form.");
        Case("ê Decarbonize", "ê Decarbonize");
        Case("Syphon Vim í", "Syphon Vim í");
        // ScreenBuffer.SingleBox/DoubleBox/ThickSingleBox use the complete
        // CP437 shade, box-drawing, and block byte range 0xb0-0xdf. It is
        // visual chrome even though the raw bytes decode as Latin-1 letters.
        Case("ÚÄ¿menuÀÄÙ", "menu");
        Case("°±²statusÛÜÝÞß", "status");

        // Menu labels: the conversation menu prefixes "{{w|[1]}} " and appends
        // "\n\n" (Popup.ShowConversation, Popup.cs:1589).
        LabelCase("{{w|[1]}} Live and drink.\n\n", "Live and drink.");
        LabelCase("{{w|[2]}} What is this place?\n\n", "What is this place?");
        LabelCase("{{[W|Tab]}} {{y|Trade}}", "Trade");
        LabelCase("{{[W|Enter]}} {{y|Accept}}", "Accept");
        LabelCase("{{[W|Escape]}} {{y|Cancel}}", "Cancel");
        LabelCase("End conversation", "End conversation");
        LabelCase("[with hotkey] label survives", "label survives");
        LabelCase("Name: &&lt;random&&gt;", "Name: random");
        LabelCase("Pet: <none>", "Pet: none");
        LabelCase("<create new>", "create new");
        // WaterRitual.DisplayText appends a coloured dashed rule followed by
        // live reputation text. Keep the latter and drop only the rule line.
        TalkCase("Share water.\n\n{{C|-----}}\nYour reputation is {{C|25}}.",
                 "Share water.\n\nYour reputation is 25.");
        TalkCase("A well-earned -- pause stays.", "A well-earned -- pause stays.");

        if (failures == 0)
        {
            Console.WriteLine("stripper: all cases pass");
            return 0;
        }
        Console.WriteLine($"stripper: {failures} failure(s)");
        return 1;
    }
}
