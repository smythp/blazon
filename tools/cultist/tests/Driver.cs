using System;
using System.Linq;
using System.Reflection;
using System.Threading;
using Blazon.Cultist;
using BepInEx;
using HarmonyLib;
using TMPro;
using UnityEngine;
using UnityEngine.SceneManagement;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem;
using UnityEngine.UI;
using SecretHistories.UI;
using SecretHistories.Entities;
using SecretHistories.Logic;

class Driver
{
    sealed class OtherPayload : SecretHistories.Abstract.ITokenPayload { }
    static void Assert(bool value, string why) { if (!value) throw new Exception(why); }
    static void Call(CultistPlugin plugin, string method, params object[] args)
    { typeof(CultistPlugin).GetMethod(method, BindingFlags.NonPublic | BindingFlags.Instance).Invoke(plugin, args); }
    static CultistPlugin Start(string socket)
    {
        Environment.SetEnvironmentVariable("BLAZON_SOCKET", socket);
        var plugin = new CultistPlugin(); Call(plugin, "Awake"); return plugin;
    }
    static void Test()
    {
        HostAccess.Forbidden = true;
        foreach (string socket in new string[] { null, "" })
        {
            var disabled = Start(socket);
            Call(disabled, "Awake"); Call(disabled, "Update"); Call(disabled, "OnDestroy");
            Call(disabled, "OnApplicationFocus", false);
            Assert(HostAccess.Reads == 0, "disabled must not read host");
            Assert(Harmony.Installs == 0 && Harmony.Unpatches == 0 && TestLogger.Messages.Count == 0, "disabled must be inert");
        }
        HostAccess.Forbidden = false;
        string missing = "/tmp/blazon-cultist-absent-" + Guid.NewGuid().ToString("N") + ".sock";
        var live = Start(missing);
        Call(live, "Awake");
        Assert(Harmony.Installs == 15, "fifteen registered hook targets, once per run");
        Assert(Harmony.Registry.Prefixes.Count == 4 && Harmony.Registry.Postfixes.Count == 15 &&
            Harmony.Registry.Prefixes.All(p => p.owner.StartsWith(CultistPlugin.PluginId + ":")),
            "all event prefix/postfix pairs are owned and installed once");
        Harmony.Registry.Postfixes.Add(new Patch { owner = "unrelated", PatchMethod = null });
        var text = new TMP_Text { Id = 1, text = "hello", ThrowOnRead = true };
        HostAccess.Forbidden = true;
        int reads = HostAccess.Reads;
        var thread = new Thread(() => {
            CultistPlugin.RawPostfix(text);
            CultistPlugin.EnterPostfix(new Token()); CultistPlugin.ExitPostfix(new Token());
            CultistPlugin.CounterPostfix(new StatusBarElementCount(), null);
            CultistPlugin.MenuPostfix(new SecretHistories.Infrastructure.MenuScreenController()); CultistPlugin.MenuDestroyedPostfix(new SecretHistories.Infrastructure.MenuScreenController());
            CultistPlugin.EndingPostfix(new GameObject().Add(new GameOverScreenController()));
            CultistPlugin.LegacyStartedPostfix(new NewGameScreenController());
            EventObservation.CompletionState completionState;
            CultistPlugin.CompletionPrefix(new Situation(), new SecretHistories.States.SituationState(), out completionState);
            EventObservation.StageState stageState;
            CultistPlugin.StagePrefix(new Situation(), new Recipe(), out stageState);
            EventObservation.ExecutionState executionState;
            CultistPlugin.ExecutionPrefix(new Situation(), out executionState);
            EventObservation.HeartbeatState heartbeatState;
            CultistPlugin.HeartbeatPrefix(new ElementStack(), 1, 0, out heartbeatState);
            Call(live, "Update"); Call(live, "OnApplicationFocus", false);
        });
        thread.Start(); thread.Join();
        Assert(HostAccess.Reads == reads, "worker callbacks never touch host");
        HostAccess.Forbidden = false;
        Assert(Harmony.Unpatches == 0, "worker callback must not read Unity");
        text.ThrowOnRead = false;
        Time.realtimeSinceStartupAsDouble = 0; Call(live, "Update");
        Time.realtimeSinceStartupAsDouble = 3; Call(live, "Update");
        CultistPlugin.RawPostfix(text);
        Assert(TestLogger.Messages.Count == 18, "fifteen installed outcomes, one canonical warning and two connection outcomes");
        Assert(TestLogger.Messages[14].Contains("installed prefix+postfix") && TestLogger.Messages[16].Contains("connected publish=Refused"), "connection attempted only after hooks");
        Call(live, "OnApplicationQuit"); Call(live, "OnDestroy"); Call(live, "Update");
        HostAccess.Forbidden = true; reads = HostAccess.Reads;
        CultistPlugin.RawPostfix(text); CultistPlugin.EnterPostfix(new Token()); CultistPlugin.ExitPostfix(new Token());
            CultistPlugin.CounterPostfix(new StatusBarElementCount(), null);
            CultistPlugin.MenuPostfix(new SecretHistories.Infrastructure.MenuScreenController()); CultistPlugin.MenuDestroyedPostfix(new SecretHistories.Infrastructure.MenuScreenController());
        CultistPlugin.EndingPostfix(new GameObject().Add(new GameOverScreenController()));
            CultistPlugin.LegacyStartedPostfix(new NewGameScreenController());
        EventObservation.CompletionState lateCompletion;
        CultistPlugin.CompletionPrefix(new Situation(), new SecretHistories.States.SituationState(), out lateCompletion);
        EventObservation.StageState lateStage;
        CultistPlugin.StagePrefix(new Situation(), new Recipe(), out lateStage);
        EventObservation.ExecutionState lateExecution;
        CultistPlugin.ExecutionPrefix(new Situation(), out lateExecution);
        EventObservation.HeartbeatState lateHeartbeat;
        CultistPlugin.HeartbeatPrefix(new ElementStack(), 1, 0, out lateHeartbeat);
        Call(live, "Update"); Call(live, "OnApplicationFocus", false);
        Assert(HostAccess.Reads == reads, "late callbacks never touch host");
        HostAccess.Forbidden = false;
        Assert(Harmony.Unpatches == 1 && Harmony.Registry.Prefixes.Count == 0 &&
            Harmony.Registry.Postfixes.Count == 1, "close only owned hooks once");
        var fail = Start(missing);
        text.ThrowOnRead = true;
        CultistPlugin.RawPostfix(text);
        Assert(Harmony.Unpatches == 2, "unexpected host exception contains and stops observation");
        Call(fail, "OnDestroy");
        int connectionLogs = TestLogger.Messages.Count(m => m.Contains("connected"));
        Harmony.Refuse = true;
        var refused = Start(missing);
        Assert(TestLogger.Messages.Count(m => m.Contains(": failed:")) == 1, "truthful failed patch outcome");
        Assert(TestLogger.Messages.Count(m => m.Contains("connected")) == connectionLogs, "failed registration cannot announce");
        Call(refused, "OnDestroy"); Harmony.Refuse = false;
        var connectionMessages = new System.Collections.Generic.List<string>();
        var connection = new CultistAdapter(missing, "connection-thread-test", connectionMessages.Add);
        var worker = new Thread(() => { connection.Connected(); connection.Mark(); connection.Capture(); connection.Stop(); }); worker.Start(); worker.Join();
        Assert(connectionMessages.Count == 0, "off-thread connection is inert");
        connection.Connected();
        int attempted = connectionMessages.Count;
        Assert(attempted == 3, "owner connection attempts once with transport warning");
        connection.Connected(); connection.Tick(0, 0, "Menu");
        Assert(connectionMessages.Count == attempted, "tick and repeated calls cannot reannounce");
        connection.Close(); attempted = connectionMessages.Count;
        connection.Connected(); connection.Mark(); connection.Capture(); connection.Stop();
        Assert(connectionMessages.Count == attempted, "closed connection is inert");
        var disabledConnection = new CultistAdapter(null, "disabled-test", connectionMessages.Add);
        disabledConnection.Connected(); disabledConnection.Mark(); disabledConnection.Capture(); disabledConnection.Close();
        Assert(connectionMessages.Count == attempted, "disabled connection is inert");
        var filter = new CultistAdapter(missing, "filter-test", null);
        for (int i = 0; i < 2000; ++i) filter.Raw(i, "test", "Menu", i * 0.001);
        Assert(filter.CacheCount == CultistAdapter.CacheLimit, "bounded cache");
        filter.Tick(63, 63, "Menu");
        Assert(filter.CacheCount == 0, "expired objects removed");
        filter.Close(); filter.Close(); filter.Raw(5, "late", "Menu", 100);
        Assert(filter.CacheCount == 0, "late calls inert");
        string cleaned;
        Assert(CardText.TryClean("<i>Restless</i> <b>longing</b><br><sprite name=forge> [Use Talk.]", out cleaned, id => "Forge") &&
            cleaned == "Restless longing Forge [Use Talk.]", "observed TMP and player instructions");
        Assert(CardText.TryClean("<color=#fff><sprite name=\"lantern\"></color>", out cleaned, id => "Lantern") && cleaned == "Lantern", "quoted sprite");
        Assert(!CardText.TryClean("@heart|hidden#|else@", out cleaned), "refinement refused");
        Assert(!CardText.TryClean("<sprite index=2>", out cleaned), "unlabelled sprite refused");
        Assert(!CardText.TryClean(new string('x', 8193), out cleaned), "text bound");
        var aspectStack = new ElementStack { Quantity = 2 };
        aspectStack.Aspects["forge"] = 4;
        aspectStack.Aspects["lantern"] = 2;
        CardObservation.View cardView;
        string cardOutcome;
        Assert(CardObservation.TryCapture(aspectStack, null, out cardView, out cardOutcome) &&
            cardOutcome == "visible_clean", "card aspect capture");
        Assert(cardView.Aspects.Length == 2 &&
            cardView.Aspects[0].Label == "Lantern" && cardView.Aspects[0].Level == 1 &&
            cardView.Aspects[1].Label == "Forge" && cardView.Aspects[1].Level == 2,
            "visible aspects use per-card levels and game sort keys");
        Assert(aspectStack.Aspects["forge"] == 4 && aspectStack.Aspects["lantern"] == 2,
            "per-card division never mutates stack aspects");
        var manyAspects = new ElementStack();
        manyAspects.Aspects.Clear();
        for (int i = 0; i < 9; ++i)
        {
            string id = "aspect" + i;
            Watchman.Get<Compendium>().Add(new SecretHistories.Entities.Element { Id = id, Label = "Aspect " + i });
            manyAspects.Aspects[id] = 1;
        }
        Assert(CardObservation.TryCapture(manyAspects, null, out cardView, out cardOutcome) &&
            cardView.AspectsAvailable && cardView.Aspects.Length == 9,
            "shipped nine-aspect cards remain readable");
        for (int i = 9; i <= CardObservation.AspectLimit; ++i)
        {
            string id = "aspect" + i;
            Watchman.Get<Compendium>().Add(new SecretHistories.Entities.Element { Id = id, Label = "Aspect " + i });
            manyAspects.Aspects[id] = 1;
        }
        Assert(CardObservation.TryCapture(manyAspects, null, out cardView, out cardOutcome) &&
            !cardView.AspectsAvailable && cardView.Name == "Health" && cardView.Aspects.Length == 0,
            "oversized optional aspects preserve card text without partial claims");
        Console.WriteLine("PASS: production plugin/adapter lifecycle, disabled state, thread boundary, fault containment, bounded cache; stubbed Unity/Harmony host only");
        TestMenuConfirmation();
    }
    static void TestMenuConfirmation()
    {
        var host = new MenuHost(true); var menu = new MenuObservation(); menu.Track(host.Controller);
        host.ShowPurge(false);
        Assert(menu.ObserveConfirmation(host.PurgeBodyBackground) == null, "hidden confirmation never reads retained text");
        host.ShowPurge(true, true);
        Assert(menu.ObserveConfirmation(host.PurgeTitleBackground) == null && !menu.IsOverlayClose(host.PurgeClose),
            "fading confirmation stays silent before label getters");
        host.ShowPurge(true);
        var view = menu.ObserveConfirmation(host.PurgeBodyBackground);
        Assert(view != null && view.Title == "Purge Save" && view.Body.StartsWith("This will irrevocably"),
            "actual background hit reads only exact title/body, not retained footer");
        Assert(menu.IsOverlayClose(host.PurgeClose) && !menu.IsOverlayClose(host.Keep),
            "Close is the exact icon; Keep retains its own label despite the same action");
        host.PurgeClose.onClick.Methods[0] = "PurgeSave";
        Assert(!menu.IsOverlayClose(host.PurgeClose), "a different action is never called Close");
        host.PurgeClose.onClick.Methods[0] = "HideCurrentOverlay";
        host.Controller.purgeConfirm.gameObject.SceneHandle = 1;
        Assert(menu.ObserveConfirmation(host.PurgeBodyBackground) == null && !menu.IsOverlayClose(host.PurgeClose),
            "foreign-scene confirmation cannot borrow controller ownership");
        host.Controller.purgeConfirm.gameObject.SceneHandle = 0;
        host.Controller.SetOverlay(host.Controller.credits);
        Assert(menu.ObserveConfirmation(host.PurgeBodyBackground) == null, "inactive sibling confirmation refuses");
        host.ShowPurge(true); host.PurgeBody.gameObject.Add(new TextMeshProUGUI { text = "duplicate" });
        Assert(menu.ObserveConfirmation(host.PurgeBodyBackground) == null, "ambiguous bound text refuses");
    }
    static int Main(string[] args)
    {
        if (args[0] == "situation") { SituationProbe.Run(); return 0; }
        if (args[0] == "event") { EventProbe.Run(); return 0; }
        if (args[0] == "test") { Test(); return 0; }
        var plugin = Start(args[0]);
        var text = new TMP_Text { Id = 7 };
        var events = new GameObject().Add(new EventSystem()); EventSystem.current = events;
        var stack = new ElementStack();
        var token = new GameObject().Add(new Token { PayloadValue = stack });
        var other = new GameObject().Add(new Token { PayloadValue = new ElementStack { Title = "Reason", Body = "A clear mind." } });
        var child = new GameObject(); child.transform.parent = token.transform;
        var slot = new GameObject(); slot.transform.parent = new GameObject().transform;
        slot.transform.parent.parent = token.transform;
        Action<GameObject> hit = obj => { events.Hits.Clear(); if (obj != null) events.Hits.Add(new RaycastResult { gameObject = obj, module = new GraphicRaycaster() }); };
        MenuHost menu = null;
        EndingHost ending = null;
        LegacyHost legacy = null;
        var ui = new InterfaceHost();
        Console.WriteLine("ready");
        string line;
        while ((line = Console.ReadLine()) != null)
        {
            Time.frameCount++;
            var parts = line.Split(new[] { '|' }, 3);
            if (parts[0] == "tick")
            {
                Time.realtimeSinceStartupAsDouble = Double.Parse(parts[1], System.Globalization.CultureInfo.InvariantCulture);
                Time.frameCount = (int)(Time.realtimeSinceStartupAsDouble * 60);
                SceneManager.Name = parts[2]; Call(plugin, "Update");
            }
            else if (parts[0] == "menu")
            {
                if (parts[1] == "new") { menu = new MenuHost(parts[2] == "saved"); CultistPlugin.MenuPostfix(menu.Controller); hit(null); }
                else if (parts[1] == "open") { menu.Controller.gameObject.activeInHierarchy = true; CultistPlugin.MenuPostfix(menu.Controller); }
                else if (parts[1] == "destroy") { CultistPlugin.MenuDestroyedPostfix(menu.Controller); menu.Controller.gameObject.activeInHierarchy = false; hit(null); }
                else if (parts[1] == "hover") { hit(menu.Labels[int.Parse(parts[2])].gameObject); Call(plugin, "Update"); }
                else if (parts[1] == "background") { hit(menu.Root); Call(plugin, "Update"); }
                else if (parts[1] == "generic")
                {
                    var obj = new GameObject(); obj.transform.parent = menu.Root.transform;
                    obj.Add(new Button());
                    var label = new GameObject(); label.transform.parent = obj.transform;
                    label.Add(new TMP_Text { text = "Visible promotion" }); hit(label); Call(plugin, "Update");
                }
                else if (parts[1] == "settle") Call(plugin, "Update");
                else menu.Change(parts[1], parts[2]);
            }
            else if (parts[0] == "retire_unrelated")
            {
                CultistPlugin.SituationRetiredPostfix(new GameObject().Add(new SituationWindow()));
                Call(plugin, "Update");
            }
            else if (parts[0] == "purge")
            {
                if (parts[1] == "show") { menu.ShowPurge(true); hit(null); }
                else if (parts[1] == "hide") { menu.ShowPurge(false); hit(null); }
                else if (parts[1] == "fade") menu.ShowPurge(true, true);
                else if (parts[1] == "settle") menu.ShowPurge(true);
                else if (parts[1] == "disable") menu.Purge.Interactable = false;
                else if (parts[1] == "enable") menu.Purge.Interactable = true;
                else if (parts[1] == "hover")
                    hit(parts[2] == "title" ? menu.PurgeTitleBackground :
                        parts[2] == "body" ? menu.PurgeBodyBackground :
                        parts[2] == "keep" ? menu.Keep.gameObject :
                        parts[2] == "purge" ? menu.Purge.gameObject : menu.PurgeClose.gameObject);
                else throw new Exception("unknown confirmation command");
                Call(plugin, "Update");
            }
            else if (parts[0] == "ending")
            {
                if (parts[1] == "new")
                {
                    var textParts = parts[2].Split(new[] { '^' }, 2);
                    ending = new EndingHost(textParts[0], textParts[1]);
                    CultistPlugin.EndingPostfix(ending.Controller);
                    hit(null);
                }
                else if (parts[1] == "fade")
                {
                    ending.Overlay.canvasRenderer.Alpha = Single.Parse(parts[2], System.Globalization.CultureInfo.InvariantCulture);
                    Call(plugin, "Update");
                }
                else if (parts[1] == "hover")
                {
                    hit(parts[2] == "title" ? ending.Title.gameObject :
                        parts[2] == "body" ? ending.Body.gameObject :
                        parts[2] == "paper" ? ending.Paper.gameObject :
                        parts[2] == "button" ? ending.ButtonLabel.gameObject :
                        parts[2] == "overlay" ? ending.Overlay.gameObject : null);
                    Call(plugin, "Update");
                }
            }
            else if (parts[0] == "legacy")
            {
                if (parts[1] == "new" || parts[1] == "replace")
                {
                    legacy = new LegacyHost();
                    CultistPlugin.LegacyStartedPostfix(legacy.Controller);
                    hit(null); Call(plugin, "Update");
                }
                else if (parts[1] == "choice") { hit(legacy.Icons[Int32.Parse(parts[2])].gameObject); Call(plugin, "Update"); }
                else if (parts[1] == "description") { hit(legacy.PanelBackground.gameObject); Call(plugin, "Update"); }
                else if (parts[1] == "preview") { hit(legacy.Previews[Int32.Parse(parts[2])].gameObject); Call(plugin, "Update"); }
                else if (parts[1] == "select") legacy.Settle(Int32.Parse(parts[2]));
                else if (parts[1] == "fade") { legacy.FadeTo(Int32.Parse(parts[2])); Call(plugin, "Update"); }
                else if (parts[1] == "settle") legacy.Settle(Int32.Parse(parts[2]));
                else if (parts[1] == "hide") { legacy.TrapHiddenPanel(); Call(plugin, "Update"); }
                else if (parts[1] == "disable") legacy.Choices[Int32.Parse(parts[2])].Interactable = false;
                else if (parts[1] == "enable") legacy.Choices[Int32.Parse(parts[2])].Interactable = true;
                else if (parts[1] == "foreign") { hit(legacy.ForeignPreview().gameObject); Call(plugin, "Update"); }
                else if (parts[1] == "button") { hit(legacy.StartLabel.gameObject); Call(plugin, "Update"); }
                else if (parts[1] == "black")
                {
                    bool hidden = parts[2] == "1";
                    legacy.Overlay.canvasRenderer.Alpha = hidden ? 1 : 0;
                    legacy.StartLabel.ThrowOnRead = hidden;
                    Call(plugin, "Update");
                }
                else throw new Exception("unknown legacy command");
            }
            else if (parts[0] == "ui")
            {
                CultistPlugin.SituationPostfix(ui.Work.Window);
                if (parts[1] == "dialog") hit(ui.Body.gameObject);
                else if (parts[1] == "dialog-title") hit(ui.Title.gameObject);
                else if (parts[1] == "dialog-hide") ui.Dialog.gameObject.activeInHierarchy = false;
                else if (parts[1] == "dialog-show") ui.Dialog.gameObject.activeInHierarchy = true;
                else if (parts[1] == "work") hit(ui.Work.Body.gameObject);
                else if (parts[1] == "work-time") { ui.Work.Countdown.gameObject.activeInHierarchy = true; ui.Work.CountdownText.text = parts[2]; }
                else if (parts[1] == "work-time-hide") ui.Work.Countdown.gameObject.activeInHierarchy = false;
                else if (parts[1] == "work-body") ui.Work.Body.text = parts[2];
                else if (parts[1] == "slot") hit(ui.Work.SlotLabel.gameObject);
                else if (parts[1] == "button") hit(ui.ButtonLabel.gameObject);
                else if (parts[1] == "footer") hit(ui.FooterLabel.gameObject);
                else if (parts[1] == "stack") hit(ui.StackControl.gameObject);
                else if (parts[1] == "counter") { ui.SetCounter(0, 0); hit(ui.CounterValue.gameObject); }
                else if (parts[1] == "counter-secondary") { ui.SetCounter(1, Int32.Parse(parts[2])); hit(ui.CounterValue.gameObject); }
                else if (parts[1] == "counter-rebind") { ui.RebindCounterToFunds(); hit(ui.CounterValue.gameObject); }
                else if (parts[1] == "close") hit(ui.Close.gameObject);
                else if (parts[1] == "verb") hit(ui.Verb.gameObject);
                else if (parts[1] == "verb-shroud") ui.ClosedSituation.IsShrouded = true;
                else if (parts[1] == "button-empty") { ui.ButtonLabel.text = ""; hit(ui.ButtonLabel.gameObject); }
                else if (parts[1] == "button-restore") ui.ButtonLabel.text = "Start [S]";
                else if (parts[1] == "setting") hit(ui.Setting.Minus.gameObject);
                else if (parts[1] == "setting-value") ui.Setting.Value.text = parts[2];
                else if (parts[1] == "keybinding") hit(ui.Keybinding.Value.gameObject);
                else if (parts[1] == "tab") hit(ui.Tab.Label.gameObject);
                Call(plugin, "Update");
            }
            else if (parts[0] == "raw")
            {
                Time.realtimeSinceStartupAsDouble = Double.Parse(parts[1], System.Globalization.CultureInfo.InvariantCulture);
                text.text = parts[2]; CultistPlugin.RawPostfix(text);
            }
            else if (parts[0] == "hover")
            {
                hit(parts[1] == "card" ? token.gameObject : parts[1] == "child" ? child :
                    parts[1] == "slot" ? slot : parts[1] == "other" ? other.gameObject :
                    parts[1] == "overlay" ? new GameObject() : null);
                if (parts[1] == "overlay") events.Hits.Add(new RaycastResult { gameObject = token.gameObject, module = new GraphicRaycaster() });
                Call(plugin, "Update");
            }
            else if (parts[0] == "enter") CultistPlugin.EnterPostfix(parts[1] == "other" ? other : token);
            else if (parts[0] == "leave") CultistPlugin.ExitPostfix(parts[1] == "other" ? other : token);
            else if (parts[0] == "text") { stack.Title = parts[1]; stack.Body = parts[2]; }
            else if (parts[0] == "illuminate") { stack.IlluminatedTitle = parts[1]; stack.IlluminatedDescription = parts[2]; }
            else if (parts[0] == "aspects")
            {
                stack.Aspects.Clear();
                if (parts[1] == "many")
                {
                    for (int i = 0; i < Int32.Parse(parts[2]); ++i)
                    {
                        string id = "many" + i;
                        Watchman.Get<Compendium>().Add(new SecretHistories.Entities.Element { Id = id, Label = "Aspect " + i });
                        stack.Aspects[id] = 1;
                    }
                }
                else if (parts[1] == "default")
                {
                    stack.Aspects.Add("forge", 2);
                    stack.Aspects.Add("lantern", 1);
                    stack.Aspects.Add("hidden.aspect", 9);
                }
            }
            else if (parts[0] == "shroud") stack.IsShrouded = parts[1] == "1";
            else if (parts[0] == "dead") token.Defunct = parts[1] == "1";
            else if (parts[0] == "payload_dead") stack.Defunct = parts[1] == "1";
            else if (parts[0] == "valid") stack.Valid = parts[1] == "1";
            else if (parts[0] == "token_valid") token.Valid = parts[1] == "1";
            else if (parts[0] == "enabled") token.enabled = parts[1] == "1";
            else if (parts[0] == "active") token.gameObject.activeInHierarchy = parts[1] == "1";
            else if (parts[0] == "payload") token.PayloadValue = parts[1] == "card" ? (object)stack : parts[1] == "new" ? new ElementStack { Title = "Passion", Body = "A bright flame." } : (object)new OtherPayload();
            else if (parts[0] == "focus")
            {
                Application.isFocused = parts[1] == "1";
                typeof(CultistPlugin).GetMethod("OnApplicationFocus", BindingFlags.NonPublic | BindingFlags.Instance).Invoke(plugin, new object[] { Application.isFocused });
            }
            else if (parts[0] == "raycase")
            {
                hit(token.gameObject);
                if (parts[1] == "nonui") events.Hits[0] = new RaycastResult { gameObject = token.gameObject, module = new BaseRaycaster() };
                else if (parts[1] == "many") for (int i = 0; i < 256; ++i) events.Hits.Add(events.Hits[0]);
                else if (parts[1] == "ambiguous")
                {
                    var ambiguous = new GameObject(); ambiguous.Add(new Token { PayloadValue = stack }); ambiguous.Add(new Token { PayloadValue = stack }); hit(ambiguous);
                }
                else if (parts[1] == "deep")
                {
                    var node = token.transform;
                    for (int i = 0; i < 33; ++i) { var descendant = new GameObject(); descendant.transform.parent = node; node = descendant.transform; }
                    hit(node.gameObject);
                }
                else if (parts[1] == "nearest")
                {
                    var childToken = new GameObject().Add(new Token { PayloadValue = new OtherPayload() }); childToken.transform.parent = token.transform; hit(childToken.gameObject);
                }
                else if (parts[1] == "position")
                {
                    Mouse.current.position.Value = new Vector2 { x = 12, y = 34 };
                    Call(plugin, "Update");
                    Assert(events.LastPosition.x == 12 && events.LastPosition.y == 34, "current mouse coordinates supplied");
                }
            }
            else if (parts[0] == "longcard") stack.Body = new string('x', 8193);
            else if (parts[0] == "scene_name") { SceneManager.Name = parts[1]; SceneManager.Handle++; }
            else if (parts[0] == "scene_same") { SceneManager.Handle++; Call(plugin, "Update"); }
            else if (parts[0] == "scene") { SceneManager.Handle++; hit(null); Call(plugin, "Update"); }
            else if (parts[0] == "keyboard") Keyboard.current = parts[1] == "1" ? new Keyboard() : null;
            else if (parts[0] == "mouse") Mouse.current = parts[1] == "1" ? new Mouse() : null;
            else if (parts[0] == "held")
            {
                Mouse.current.leftButton.Pressed = parts[1] == "left";
                Mouse.current.rightButton.Pressed = parts[1] == "right";
                Mouse.current.middleButton.Pressed = parts[1] == "middle";
            }
            else if (parts[0] == "events") EventSystem.current = parts[1] == "1" ? events : null;
            else if (parts[0] == "bindlimit")
            {
                PlayerInput.all.Clear();
                if (parts[1] == "players")
                    for (int i = 0; i < 17; ++i) PlayerInput.all.Add(new PlayerInput());
                else
                {
                    var actions = new InputActionAsset();
                    for (int i = 0; i < 1025; ++i) actions.bindings.Add(new InputBinding { path = "<Keyboard>/x" });
                    PlayerInput.all.Add(new PlayerInput { actions = actions });
                }
            }
            else if (parts[0] == "raythrow") events.ThrowOnRaycast = parts[1] == "1";
            else if (parts[0] == "bind" || parts[0] == "override")
            {
                PlayerInput.all.Clear();
                if (parts[1] != "none")
                {
                    var actions = new InputActionAsset(); actions.bindings.Add(new InputBinding { path = "<Keyboard>/" + parts[1],
                        overridePath = parts[0] == "override" ? (parts[2] == "disabled" ? "" : "<Keyboard>/" + parts[2]) : null });
                    PlayerInput.all.Add(new PlayerInput { actions = actions });
                }
            }
            else if (parts[0] == "reset_game") CultistPlugin.GameResetPostfix();
            else if (parts[0] == "event")
            {
                if (parts[1] == "completion")
                {
                    var recipe = new Recipe { Label = parts[2] };
                    var completed = new Situation { StateIdentifier = SecretHistories.Enums.StateEnum.RequiringExecution,
                        CurrentRecipe = recipe, LastExecutedRecipe = recipe, Verb = new Verb { Label = "Work" }, IsOpen = false };
                    var requested = new SecretHistories.States.SituationState { Identifier = SecretHistories.Enums.StateEnum.Complete };
                    EventObservation.CompletionState state;
                    CultistPlugin.CompletionPrefix(completed, requested, out state);
                    completed.StateIdentifier = SecretHistories.Enums.StateEnum.Complete;
                    CultistPlugin.CompletionPostfix(completed, state);
                }
                else if (parts[1] == "stage")
                {
                    var previous = new Recipe { Label = "Previous", Warmup = 15 };
                    var next = new Recipe { Label = parts[2], Warmup = 60 };
                    var staged = new Situation { StateIdentifier = SecretHistories.Enums.StateEnum.RequiringExecution,
                        CurrentRecipe = previous, FallbackRecipe = previous, LastExecutedRecipe = previous,
                        Verb = new Verb { Label = "Work" }, TimeRemaining = 15,
                        Token = new GameObject().Add(new Token {
                            Sphere = new GameObject().Add(new SecretHistories.Spheres.Sphere()) }) };
                    EventObservation.StageState state;
                    CultistPlugin.StagePrefix(staged, next, out state);
                    staged.CurrentRecipe = staged.FallbackRecipe = next;
                    staged.StateIdentifier = SecretHistories.Enums.StateEnum.Ongoing; staged.TimeRemaining = 60;
                    CultistPlugin.StagePostfix(staged, next, state);
                }
                else if (parts[1] == "selfremove")
                {
                    var recipe = new Recipe { Label = parts[2], Warmup = 30 };
                    var removed = new Situation { StateIdentifier = SecretHistories.Enums.StateEnum.RequiringExecution,
                        CurrentRecipe = recipe, FallbackRecipe = recipe, Verb = new Verb { Label = "Work" },
                        TimeRemaining = 0, Token = new GameObject().Add(new Token {
                            Sphere = new GameObject().Add(new SecretHistories.Spheres.Sphere()) }) };
                    EventObservation.ExecutionState state;
                    CultistPlugin.ExecutionPrefix(removed, out state);
                    removed.LastExecutedRecipe = recipe; removed.Defunct = true;
                    CultistPlugin.ExecutionPostfix(removed, state);
                }
                else if (parts[1] == "recovery")
                {
                    var values = parts[2].Split(',');
                    string from = values[0]; int count = Int32.Parse(values[1]);
                    string target = from == "concentration" ? "reason" :
                        from == "fatigue" ? "health" : "passion";
                    string label = target == "reason" ? "Reason" : target == "health" ? "Health" : "Passion";
                    var recovered = new ElementStack { Quantity = count,
                        Element = new Element { Id = from, Label = from, DecayTo = target, Decays = true },
                        Shadow = new Timeshadow(60, 0.01f, false) };
                    recovered.SetToken(new GameObject().Add(new Token { Sphere = new GameObject().Add(new SecretHistories.Spheres.Sphere()) }));
                    EventObservation.HeartbeatState state;
                    CultistPlugin.HeartbeatPrefix(recovered, 0.01f, 0, out state);
                    state.Shadow.SpendTime(0.01f);
                    recovered.Shadow = new Timeshadow(0, 0, false);
                    recovered.Element = new Element { Id = target, Label = label };
                    CultistPlugin.HeartbeatPostfix(recovered, 0.01f, 0, state);
                }
                else if (parts[1] == "expired")
                {
                    var values = parts[2].Split(',');
                    string id = values[0] == "Fleeting Reminiscence" ? "fleeting" :
                        values[0].ToLowerInvariant();
                    var expired = new ElementStack { Quantity = Int32.Parse(values[1]),
                        Element = new Element { Id = id, Label = values[0], DecayTo = null, Decays = true },
                        Shadow = new Timeshadow(60, 0.01f, false) };
                    expired.SetToken(new GameObject().Add(new Token { Sphere = new GameObject().Add(new SecretHistories.Spheres.Sphere()) }));
                    EventObservation.HeartbeatState state;
                    CultistPlugin.HeartbeatPrefix(expired, 0.01f, 0, out state);
                    state.Shadow.SpendTime(0.01f);
                    expired.Defunct = true;
                    expired.GetToken().Defunct = true;
                    CultistPlugin.HeartbeatPostfix(expired, 0.01f, 0, state);
                }
                else if (parts[1] == "transform")
                {
                    var values = parts[2].Split(',');
                    var transformed = new ElementStack { Quantity = Int32.Parse(values[2]),
                        Element = new Element { Id = values[0].ToLowerInvariant(), Label = values[0],
                            DecayTo = values[1].ToLowerInvariant(), Decays = true },
                        Shadow = new Timeshadow(60, 0.01f, false) };
                    transformed.SetToken(new GameObject().Add(new Token { Sphere = new GameObject().Add(new SecretHistories.Spheres.Sphere()) }));
                    EventObservation.HeartbeatState state;
                    CultistPlugin.HeartbeatPrefix(transformed, 0.01f, 0, out state);
                    state.Shadow.SpendTime(0.01f);
                    transformed.Shadow = new Timeshadow(180, 180, false);
                    transformed.Element = new Element { Id = values[1].ToLowerInvariant(), Label = values[1] };
                    CultistPlugin.HeartbeatPostfix(transformed, 0.01f, 0, state);
                }
            }
            else if (parts[0] == "key" || parts[0] == "keytwice")
            {
                if (Keyboard.current != null)
                {
                    string keys = parts[1] == "both" ? "f3,f4" : parts[1] == "all" ? "f3,f4,f6,f8,f12,f11" : parts[1];
                    Keyboard.current.f3Key.Pressed = keys.Split(',').Contains("f3");
                    Keyboard.current.f4Key.Pressed = keys.Split(',').Contains("f4");
                    Keyboard.current.f6Key.Pressed = keys.Split(',').Contains("f6");
                    Keyboard.current.f11Key.Pressed = keys.Split(',').Contains("f11");
                    Keyboard.current.f12Key.Pressed = keys.Split(',').Contains("f12");
                    Keyboard.current.f8Key.Pressed = keys.Split(',').Contains("f8");
                    Keyboard.current.leftShiftKey.Pressed = keys.Split(',').Contains("shift");
                }
                Call(plugin, "Update");
                if (parts[0] == "keytwice") Call(plugin, "Update");
                if (Keyboard.current != null)
                    Keyboard.current.f3Key.Pressed = Keyboard.current.f4Key.Pressed =
                        Keyboard.current.f6Key.Pressed = Keyboard.current.f8Key.Pressed = Keyboard.current.f11Key.Pressed =
                        Keyboard.current.f12Key.Pressed = Keyboard.current.leftShiftKey.Pressed = false;
            }
            else if (parts[0] == "long") { text.text = new string('x', 8193); CultistPlugin.RawPostfix(text); }
            else if (parts[0] == "close") { Call(plugin, "OnApplicationQuit"); Call(plugin, "OnDestroy"); }
            else if (parts[0] == "new") { plugin = Start(args[0]); }
            else if (parts[0] == "diagnostics")
            {
                // Hex keeps the command protocol one line without JSON dependencies.
                Console.WriteLine("logs:" + BitConverter.ToString(System.Text.Encoding.UTF8.GetBytes(String.Join("\n", TestLogger.Messages))).Replace("-", ""));
                TestLogger.Messages.Clear();
                continue;
            }
            else if (parts[0] == "exit") break;
            else throw new Exception("unknown command");
            Console.WriteLine("ok");
        }
        Call(plugin, "OnDestroy"); return 0;
    }
}
