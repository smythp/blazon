using System;
using System.Collections.Generic;

namespace Blazon
{
    /// <summary>Native Look fields, kept separate for Voice to order.</summary>
    public sealed class BlazonLookText
    {
        public readonly string Name, Body, Health, Attitude, Difficulty;
        public readonly long Mask;
        private readonly string popupBody, popupTitle;

        public BlazonLookText(string name, string body, string health,
            string attitude, string difficulty)
        {
            Name = Clean(name);
            Body = Clean(body);
            Health = Clean(health);
            Attitude = Clean(attitude);
            Difficulty = Clean(difficulty);
            Mask = (Health.Length > 0 ? 1 : 0)
                | (Attitude.Length > 0 ? 2 : 0) | (Difficulty.Length > 0 ? 4 : 0);
            // Recognition only: these are Description.HandleEvent's native
            // popup arguments, NOT the spoken composition. Build before
            // stripping so formatting-boundary whitespace is preserved.
            string subheader = string.IsNullOrEmpty(attitude) ? difficulty
                : string.IsNullOrEmpty(difficulty) ? attitude : attitude + ", " + difficulty;
            popupTitle = Clean(name + (string.IsNullOrEmpty(subheader) ? "" : "\n" + subheader));
            popupBody = Clean(body + (string.IsNullOrEmpty(health) ? "" : "\n\n" + health));
        }

        private static string Clean(string value)
        {
            return BlazonMarkup.Strip(value ?? "").Trim();
        }

        public bool MatchesPopup(string body, string title)
        {
            return (body ?? "").Trim() == popupBody && (title ?? "").Trim() == popupTitle;
        }
    }

    /// <summary>
    /// A token spans only a native inventory Look action, which blocks until
    /// its popup closes. Capture once from its own object's tooltip; consume
    /// once on an exactly matching popup. UI reads and game-thread writes
    /// share this lock, never held while calling the bridge or game.
    /// </summary>
    public static class BlazonLookActions
    {
        public sealed class Token
        {
            internal readonly object Owner;
            internal BlazonLookText Text;
            internal bool Captured, Consumed;
            internal Token(object owner) { Owner = owner; }
        }

        private static readonly object gate = new object();
        private static readonly List<Token> active = new List<Token>();

        public static Token Begin(object owner)
        {
            var token = new Token(owner);
            lock (gate) active.Add(token);
            return token;
        }

        public static void Capture(Token token, object owner, BlazonLookText text)
        {
            lock (gate)
            {
                if (token == null || !active.Contains(token) || token.Captured
                    || !ReferenceEquals(token.Owner, owner)) return;
                token.Text = text;
                token.Captured = true;
            }
        }

        public static BlazonLookText Claim(string body, string title)
        {
            lock (gate)
            {
                if (active.Count == 0) return null;
                Token token = active[active.Count - 1];
                if (token.Consumed || token.Text == null
                    || !token.Text.MatchesPopup(body, title)) return null;
                token.Consumed = true;
                return token.Text;
            }
        }

        public static void End(Token token)
        {
            lock (gate) active.Remove(token);
        }
    }
}
