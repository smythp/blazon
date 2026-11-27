using System;
using System.Threading;

namespace Blazon
{
    /// <summary>
    /// Game-state reads belong on the game thread. The ticker runs on
    /// Unity's main thread while XRLCore runs turns on its own; both asking
    /// a GameObject for its DisplayName at once share the pooled
    /// GetDisplayNameEvent and its DescriptionBuilder dictionary. Concurrent
    /// writes can throw InvalidOperationException, as when AnnounceHere
    /// reads a name while trade renames items. The game thread drains
    /// GameManager.gameQueue in XRLCore.RenderBase (:2604), which the main
    /// loop runs every frame while the Stage waits for the player - and
    /// nowhere else a listener presses a key: getvk pumps the queue only
    /// with pumpActions, which the modern menus never pass, the looker
    /// drains only when its object changes (Look.cs:648-663), the picker
    /// never, and the character sheet, trade, the book and every modern
    /// popup hold the game thread blocked in .Result. Queue reads only on the
    /// Stage and run them inline elsewhere. A queued F10 at the main menu
    /// could otherwise wait until the first render of a loaded game.
    /// </summary>
    public static class BlazonGameThread
    {
        public const string StageView = "Stage";

        /// <summary>Run action on the game thread: at once when already
        /// there (or when no game manager exists yet), else queued. Errors
        /// inside are counted under site.</summary>
        public static void Run(string site, Action action)
        {
            GameManager manager = GameManager.Instance;
            if (manager == null || manager.gameQueue == null
                || manager.gameQueue.threadContext == null
                || Thread.CurrentThread == manager.gameQueue.threadContext
                || manager.CurrentGameView != StageView)
            {
                Guarded(site, action);
                return;
            }
            manager.gameQueue.queueTask(delegate { Guarded(site, action); });
        }

        /// <summary>Like Run, but through the game's own singleton queue:
        /// while a task with this id is still queued, another is not
        /// added, and a queue the game clears without running it
        /// (XRLCore.Reset at XRLCore.cs:519 on load, NewGame at :2839)
        /// drops it, so the next call queues afresh. This lets pollers keep
        /// one request pending and recover when the queue is cleared.</summary>
        public static void RunSingleton(string site, string taskId, Action action)
        {
            GameManager manager = GameManager.Instance;
            if (manager == null || manager.gameQueue == null
                || manager.gameQueue.threadContext == null
                || Thread.CurrentThread == manager.gameQueue.threadContext
                || manager.CurrentGameView != StageView)
            {
                Guarded(site, action);
                return;
            }
            manager.gameQueue.queueSingletonTask(taskId, delegate { Guarded(site, action); });
        }

        private static void Guarded(string site, Action action)
        {
            try
            {
                action();
            }
            catch (Exception error)
            {
                BlazonBridge.CountError(site, error);
            }
        }
    }
}
