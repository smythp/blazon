using System;
using System.Collections.Generic;

namespace Blazon.Cultist
{
    public enum EventNoticeKind { Completion, Stage, Recovery, Expiry, Ending, HistoryEmpty }

    // Immutable, source-owned facts only. No Unity or game object may enter
    // the delivery queue or the bounded review history.
    public sealed class EventNotice
    {
        public EventNoticeKind Kind { get; private set; }
        public string ActionLabel { get; private set; }
        public string StageLabel { get; private set; }
        public string ResultLabel { get; private set; }
        public string ResourceId { get; private set; }
        public string ResourceLabel { get; private set; }
        public string FromId { get; private set; }
        public string PreviousId { get; private set; }
        public string PreviousLabel { get; private set; }
        public string ResultId { get; private set; }
        public string Title { get; private set; }
        public string Body { get; private set; }
        public int Count { get; private set; }

        private EventNotice(EventNoticeKind kind) { Kind = kind; }

        public static EventNotice Completion(string actionLabel, string resultLabel)
        {
            if (String.IsNullOrEmpty(actionLabel)) throw new ArgumentException("action label");
            return new EventNotice(EventNoticeKind.Completion) {
                ActionLabel = actionLabel, ResultLabel = resultLabel
            };
        }

        public static EventNotice Stage(string stageLabel)
        {
            if (String.IsNullOrEmpty(stageLabel)) throw new ArgumentException("stage label");
            return new EventNotice(EventNoticeKind.Stage) { StageLabel = stageLabel };
        }

        public static EventNotice Recovery(string resourceId, string resourceLabel, string fromId, int count)
        {
            if (String.IsNullOrEmpty(resourceId) || String.IsNullOrEmpty(resourceLabel) ||
                String.IsNullOrEmpty(fromId) || count <= 0) throw new ArgumentException("recovery fact");
            return new EventNotice(EventNoticeKind.Recovery) {
                ResourceId = resourceId, ResourceLabel = resourceLabel,
                FromId = fromId, Count = count
            };
        }

        public static EventNotice Expiry(string previousId, string previousLabel,
            string resultId, string resultLabel, int count)
        {
            if (String.IsNullOrEmpty(previousId) || String.IsNullOrEmpty(previousLabel) || count <= 0 ||
                (String.IsNullOrEmpty(resultId) != String.IsNullOrEmpty(resultLabel)))
                throw new ArgumentException("expiry fact");
            return new EventNotice(EventNoticeKind.Expiry) {
                PreviousId = previousId, PreviousLabel = previousLabel,
                ResultId = resultId, ResultLabel = resultLabel, Count = count
            };
        }

        public static EventNotice HistoryEmpty()
        { return new EventNotice(EventNoticeKind.HistoryEmpty); }

        public static EventNotice Ending(string title, string body)
        {
            if (String.IsNullOrEmpty(title) || String.IsNullOrEmpty(body))
                throw new ArgumentException("ending fact");
            return new EventNotice(EventNoticeKind.Ending) { Title = title, Body = body };
        }

        public EventNotice AddRecovery(EventNotice other)
        {
            if (other == null || Kind != EventNoticeKind.Recovery || other.Kind != Kind ||
                ResourceId != other.ResourceId)
                throw new ArgumentException("incompatible recovery");
            long total = (long)Count + other.Count;
            if (total > Int32.MaxValue) total = Int32.MaxValue;
            return Recovery(ResourceId, other.ResourceLabel,
                FromId == other.FromId ? FromId : "multiple", (int)total);
        }
    }

    public sealed class EventHistory
    {
        private readonly int capacity;
        private readonly List<EventNotice> notices = new List<EventNotice>();
        private int cursor = -1;

        public EventHistory(int capacity)
        {
            if (capacity <= 0) throw new ArgumentOutOfRangeException("capacity");
            this.capacity = capacity;
        }

        public int Count { get { return notices.Count; } }
        public int Position { get { return cursor; } }

        public void Add(EventNotice notice)
        {
            if (notice == null || notice.Kind == EventNoticeKind.HistoryEmpty)
                throw new ArgumentException("history notice");
            notices.Insert(0, notice);
            if (notices.Count > capacity) notices.RemoveAt(notices.Count - 1);
            // A new fact makes the latest item the current review position.
            cursor = 0;
        }

        public EventNotice Latest()
        {
            if (notices.Count == 0) { cursor = -1; return null; }
            cursor = 0;
            return notices[0];
        }

        public EventNotice Older()
        {
            if (notices.Count == 0) { cursor = -1; return null; }
            if (cursor < 0) cursor = 0;
            else if (cursor < notices.Count - 1) cursor++;
            return notices[cursor];
        }

        public void Clear()
        {
            notices.Clear();
            cursor = -1;
        }
    }
}
