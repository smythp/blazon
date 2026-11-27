// Only unavailable Unity/BepInEx/Harmony host boundaries are substituted.
using System;
using System.Collections.Generic;
using System.Reflection;
namespace UnityEngine
{
    public struct Vector3 { public float x, y, z; }
    public class Object
    {
        public int Id;
        public int GetInstanceID() { HostAccess.Read(); return Id; }
    }
    public class Component : Object
    {
        public GameObject gameObject;
        public Transform transform { get { HostAccess.Read(); return gameObject.transform; } }
    }
    public class RectTransform : Transform { }
    public class Behaviour : Component
    {
        public bool enabled = true;
        public bool isActiveAndEnabled { get { HostAccess.Read(); return enabled && gameObject.activeInHierarchy; } }
    }
    public class Transform : Component
    {
        private Transform ancestor;
        public readonly List<Transform> Children = new List<Transform>();
        public Transform parent { get { return ancestor; } set { if (ancestor != null) ancestor.Children.Remove(this); ancestor = value; if (ancestor != null) ancestor.Children.Add(this); } }
        public int childCount { get { HostAccess.Read(); return Children.Count; } }
        public Transform GetChild(int index) { HostAccess.Read(); return Children[index]; }
        public T[] GetComponents<T>() where T : Component
        { HostAccess.Read(); return gameObject.Components.FindAll(c => c is T).ConvertAll(c => (T)c).ToArray(); }
    }
    public class GameObject : Object
    {
        public string name;
        public bool activeInHierarchy = true;
        public int SceneHandle;
        public bool SceneLoaded = true;
        public UnityEngine.SceneManagement.Scene scene
        { get { HostAccess.Read(); return new UnityEngine.SceneManagement.Scene { name = "Host", handle = SceneHandle, isLoaded = SceneLoaded }; } }
        public readonly Transform transform;
        public readonly List<Component> Components = new List<Component>();
        public GameObject() { transform = new Transform { gameObject = this }; }
        public T Add<T>(T component) where T : Component
        { component.gameObject = this; Components.Add(component); return component; }
        public void SetActive(bool value) { activeInHierarchy = value; }
    }
    public class Coroutine : Object { }
    public class Canvas : Behaviour { }
    public class CanvasGroup : Behaviour { public float alpha = 1f; }
    public class CanvasRenderer : Object
    {
        public float Alpha = 1f;
        public float GetAlpha() { HostAccess.Read(); return Alpha; }
    }
    public struct Vector2 { public float x, y; }
    public struct Color { public float r, g, b, a; }
    public static class Application
    {
        private static bool focused = true;
        public static bool isFocused { get { HostAccess.Read(); return focused; } set { focused = value; } }
    }
    public static class Time
    {
        public static double realtimeSinceStartupAsDouble;
        public static int frameCount;
    }
}
namespace UnityEngine.SceneManagement
{
    public struct Scene { public string name; public int handle; public bool isLoaded; }
    public static class SceneManager
    {
        public static string Name = "Menu";
        public static int Handle;
        public static Scene GetActiveScene() { HostAccess.Read(); return new Scene { name = Name, handle = Handle, isLoaded = true }; }
    }
}
namespace TMPro
{
    public class TMP_Text : UnityEngine.Behaviour
    {
        private string value;
        public float alpha = 1;
        public UnityEngine.Color color = new UnityEngine.Color { r = 1, g = 1, b = 1, a = 1 };
        public bool ThrowOnRead;
        public virtual string text
        {
            get { HostAccess.Read(); if (ThrowOnRead) throw new InvalidOperationException("host getter failed"); return value; }
            set { this.value = value; }
        }
    }
    public class TextMeshProUGUI : TMP_Text { }
    public class TMP_InputField : UnityEngine.Behaviour
    {
        public TMP_Text textComponent;
        public bool Interactable = true;
        public bool IsInteractable() { HostAccess.Read(); return Interactable; }
    }
}
namespace BepInEx
{
    public sealed class BepInPlugin : Attribute
    { public BepInPlugin(string id, string name, string version) { } }
    public sealed class TestLogger
    {
        public static readonly List<string> Messages = new List<string>();
        public void LogInfo(object message) { Messages.Add(message.ToString()); }
    }
    public class BaseUnityPlugin : UnityEngine.Object
    { public readonly TestLogger Logger = new TestLogger(); }
}
namespace HarmonyLib
{
    public static class AccessTools
    { public static MethodInfo PropertySetter(Type type, string name) { return type.GetProperty(name).GetSetMethod(); } }
    public class HarmonyMethod
    { public readonly MethodInfo Method; public HarmonyMethod(MethodInfo method) { Method = method; } }
    public class Patch
    { public string owner; public MethodInfo PatchMethod; }
    public class Patches
    {
        public readonly List<Patch> Prefixes = new List<Patch>();
        public readonly List<Patch> Postfixes = new List<Patch>();
    }
    public class Harmony
    {
        public readonly string Id;
        public static readonly Patches Registry = new Patches();
        public static int Installs, Unpatches;
        public static bool Refuse;
        public Harmony(string id) { Id = id; }
        public void Patch(MethodInfo target, HarmonyMethod prefix = null, HarmonyMethod postfix = null)
        {
            if (Refuse) throw new InvalidOperationException("stub patch refusal");
            Installs++;
            if (prefix != null) Registry.Prefixes.Add(new Patch { owner = Id, PatchMethod = prefix.Method });
            if (postfix != null) Registry.Postfixes.Add(new Patch { owner = Id, PatchMethod = postfix.Method });
        }
        public static Patches GetPatchInfo(MethodInfo target) { return Registry; }
        public void UnpatchSelf()
        { Unpatches++; Registry.Prefixes.RemoveAll(p => p.owner == Id); Registry.Postfixes.RemoveAll(p => p.owner == Id); }
    }
}

// Any off-thread/late host access is a test failure, including null-like probes
// routed through properties. Token text getters also detect shroud leaks.
public static class HostAccess
{
    public static bool Forbidden;
    public static int Reads;
    public static void Read() { Reads++; if (Forbidden) throw new Exception("forbidden host access"); }
}
namespace UnityEngine.EventSystems
{
    public class PointerEventData
    {
        public UnityEngine.Vector2 position;
        public PointerEventData(EventSystem events) { }
    }
    public class BaseRaycaster { }
    public struct RaycastResult { public UnityEngine.GameObject gameObject; public BaseRaycaster module; }
    public class EventSystem : UnityEngine.Behaviour
    {
        private static EventSystem instance;
        public static EventSystem current { get { HostAccess.Read(); return instance; } set { instance = value; } }
        public readonly List<RaycastResult> Hits = new List<RaycastResult>();
        public UnityEngine.Vector2 LastPosition;
        public bool ThrowOnRaycast;
        public void RaycastAll(PointerEventData data, List<RaycastResult> hits)
        { HostAccess.Read(); if (ThrowOnRaycast) throw new Exception("raycast failed"); LastPosition = data.position; hits.AddRange(Hits); }
    }
}
namespace UnityEngine.UI
{
    public class Selectable : UnityEngine.Behaviour { }
    public class Toggle : Selectable
    {
        public bool Interactable = true;
        public bool isOn;
        public bool IsInteractable() { HostAccess.Read(); return Interactable; }
    }
    public class Button : Selectable
    {
        public bool Interactable = true;
        public bool IsInteractable() { HostAccess.Read(); return Interactable; }
        public readonly ClickEvent onClick = new ClickEvent();
    }
    public class ClickEvent
    {
        public readonly List<UnityEngine.Object> Targets = new List<UnityEngine.Object>();
        public readonly List<string> Methods = new List<string>();
        public void Bind(UnityEngine.Object target, string method) { Targets.Add(target); Methods.Add(method); }
        public UnityEngine.Events.UnityEventCallState State = UnityEngine.Events.UnityEventCallState.RuntimeOnly;
        public UnityEngine.Events.UnityEventCallState GetPersistentListenerState(int i) { return State; }
        public int GetPersistentEventCount() { HostAccess.Read(); return Targets.Count; }
        public UnityEngine.Object GetPersistentTarget(int i) { HostAccess.Read(); return Targets[i]; }
        public string GetPersistentMethodName(int i) { HostAccess.Read(); return Methods[i]; }
    }
    public class GraphicRaycaster : UnityEngine.EventSystems.BaseRaycaster { }
    public class Image : UnityEngine.Behaviour
    {
        public UnityEngine.Color color = new UnityEngine.Color { r = 1, g = 1, b = 1, a = 1 };
        public UnityEngine.CanvasRenderer canvasRenderer = new UnityEngine.CanvasRenderer();
    }
    public class Slider : UnityEngine.Behaviour
    {
        public bool Interactable = true;
        public bool IsInteractable() { HostAccess.Read(); return Interactable; }
    }
}
namespace UnityEngine.InputSystem.Controls
{
    public class ButtonControl
    {
        public bool Pressed;
        public bool isPressed { get { HostAccess.Read(); return Pressed; } }
    }
    public class KeyControl
    {
        public string path;
        public bool Pressed;
        public bool wasPressedThisFrame { get { HostAccess.Read(); return Pressed; } }
        public bool isPressed { get { HostAccess.Read(); return Pressed; } }
    }
    public class Vector2Control
    {
        public UnityEngine.Vector2 Value;
        public UnityEngine.Vector2 ReadValue() { HostAccess.Read(); return Value; }
    }
}
namespace UnityEngine.InputSystem
{
    using UnityEngine.InputSystem.Controls;
    public class Keyboard
    {
        private static Keyboard instance = new Keyboard();
        public static Keyboard current { get { HostAccess.Read(); return instance; } set { instance = value; } }
        public readonly KeyControl f3Key = new KeyControl { path = "<Keyboard>/f3" };
        public readonly KeyControl f4Key = new KeyControl { path = "<Keyboard>/f4" };
        public readonly KeyControl f6Key = new KeyControl { path = "<Keyboard>/f6" };
        public readonly KeyControl f11Key = new KeyControl { path = "<Keyboard>/f11" };
        public readonly KeyControl f12Key = new KeyControl { path = "<Keyboard>/f12" };
        public readonly KeyControl f8Key = new KeyControl { path = "<Keyboard>/f8" };
        public readonly KeyControl leftShiftKey = new KeyControl { path = "<Keyboard>/leftShift" };
        public readonly KeyControl rightShiftKey = new KeyControl { path = "<Keyboard>/rightShift" };
    }
    public class Mouse
    {
        private static Mouse instance = new Mouse();
        public static Mouse current { get { HostAccess.Read(); return instance; } set { instance = value; } }
        public readonly Vector2Control position = new Vector2Control();
        public readonly ButtonControl leftButton = new ButtonControl();
        public readonly ButtonControl rightButton = new ButtonControl();
        public readonly ButtonControl middleButton = new ButtonControl();
    }
    public struct InputBinding
    {
        public string path, overridePath;
        public string effectivePath { get { return overridePath ?? path; } }
    }
    public class InputActionAsset { public readonly List<InputBinding> bindings = new List<InputBinding>(); }
    public class PlayerInput
    {
        public static readonly List<PlayerInput> all = new List<PlayerInput>();
        public InputActionAsset actions;
    }
    public static class InputControlPath
    {
        public static bool Matches(string path, KeyControl key)
        { return path.Equals(key.path, StringComparison.OrdinalIgnoreCase) || path == "<Keyboard>/*"; }
    }
}
namespace SecretHistories.UI
{
    public abstract class AbstractSettingControl : UnityEngine.Behaviour
    {
        public abstract string SettingId { get; }
        public abstract string TabId { get; }
    }
    public class SliderSettingControl : AbstractSettingControl
    {
        private TMPro.TextMeshProUGUI SliderHint;
        private UnityEngine.UI.Slider Slider;
        private TMPro.TextMeshProUGUI SliderValueLabel;
        public string SettingName = "UIScaling", Tab = "Sight";
        public bool ThrowOnIdentity;
        public override string SettingId { get { HostAccess.Read(); if (ThrowOnIdentity) throw new Exception("identity read"); return SettingName; } }
        public override string TabId { get { return Tab; } }
        public void Bind(TMPro.TextMeshProUGUI hint, UnityEngine.UI.Slider slider, TMPro.TextMeshProUGUI value)
        { SliderHint = hint; Slider = slider; SliderValueLabel = value; }
        public bool InspectBindings()
        { return SliderHint != null && Slider != null && SliderValueLabel != null; }
    }
    public class CanvasGroupFader : UnityEngine.Behaviour
    {
        public float Alpha;
        public bool Appearing;
        private UnityEngine.Coroutine _changeCoroutine;
        public void SetFading(bool value) { _changeCoroutine = value ? new UnityEngine.Coroutine() : null; }
        public bool Changing() { return _changeCoroutine != null; }
        public bool IsFullyVisible() { HostAccess.Read(); return Alpha >= 1; }
        public bool IsAppearing() { HostAccess.Read(); return Appearing; }
        public bool IsInvisible() { HostAccess.Read(); return Alpha <= 0; }
    }
    public class NavigationAnimation : UnityEngine.Behaviour
    {
        private bool isBusy;
        public void SetBusy(bool value) { isBusy = value; }
        public bool Busy { get { return isBusy; } }
    }
    public class AbstractDetailsWindow : NavigationAnimation
    {
        protected TMPro.TextMeshProUGUI title, description;
        public void BindLabels(TMPro.TextMeshProUGUI heading, TMPro.TextMeshProUGUI body) { title = heading; description = body; }
    }
    public class SlotDetailsWindow : AbstractDetailsWindow { }
    public class NotificationWindow : NavigationAnimation
    {
        private TMPro.TextMeshProUGUI _titleTxt, _descriptionTxt, _additionalText;
        public void BindLabels(TMPro.TextMeshProUGUI title, TMPro.TextMeshProUGUI body, TMPro.TextMeshProUGUI additional)
        { _titleTxt = title; _descriptionTxt = body; _additionalText = additional; }
        public string Title { get { return _titleTxt.text; } }
        public string Description { get { return _descriptionTxt.text; } }
        public string AdditionalText { get { return _additionalText.text; } }
    }
    public class Token : UnityEngine.Behaviour
    {
        public bool Defunct;
        public SecretHistories.Spheres.Sphere Sphere { get; set; }
        private SecretHistories.Abstract.ITokenPayload _payload;
        private object loosePayload;
        public object PayloadValue
        {
            get { return loosePayload; }
            set { loosePayload = value; _payload = value as SecretHistories.Abstract.ITokenPayload; }
        }
        public object Payload { get { HostAccess.Read(); return (object)_payload ?? loosePayload; } }
        public SecretHistories.IManifestation ManifestationValue;
        public SecretHistories.IManifestation GetManifestation() { HostAccess.Read(); return ManifestationValue; }
        public bool Valid = true;
        public bool IsValid() { HostAccess.Read(); return Valid; }
        public void OnPointerEnter(UnityEngine.EventSystems.PointerEventData data) { }
        public void OnPointerExit(UnityEngine.EventSystems.PointerEventData data) { }
    }
    public class ElementStack : SecretHistories.Abstract.ITokenPayload
    {
        public bool Defunct, IsShrouded, Valid = true;
        public int Quantity = 1;
        public SecretHistories.Entities.Element Element = new SecretHistories.Entities.Element {
            Id = "health", Label = "Health"
        };
        public string EntityId { get { HostAccess.Read(); return Element.Id; } }
        public SecretHistories.Logic.Timeshadow Shadow = new SecretHistories.Logic.Timeshadow(60, 60, false);
        public SecretHistories.Logic.Timeshadow GetTimeshadow() { HostAccess.Read(); return Shadow; }
        private Token directToken;
        public Token GetToken() { HostAccess.Read(); return directToken; }
        public void SetToken(Token token) { directToken = token; token.PayloadValue = this; }
        public void ExecuteHeartbeat(float seconds, float metaseconds) { }
        public string Title = "Health", Body = "My health is good.", IlluminatedTitle, IlluminatedDescription;
        public int TextReads, AspectReads;
        public SecretHistories.Core.AspectsDictionary Aspects = new SecretHistories.Core.AspectsDictionary {
            { "forge", 2 }, { "lantern", 1 }, { "hidden.aspect", 9 }
        };
        private void ReadText()
        { HostAccess.Read(); TextReads++; if (IsShrouded) throw new Exception("hidden card text read"); }
        public string MetafictionalLabel { get { ReadText(); return IlluminatedTitle ?? Title; } }
        public string Description { get { ReadText(); return Body; } }
        public SecretHistories.Core.AspectsDictionary GetAspects(bool includeSelf = true)
        {
            HostAccess.Read(); AspectReads++;
            if (IsShrouded) throw new Exception("hidden card aspects read");
            return new SecretHistories.Core.AspectsDictionary(Aspects);
        }
        public bool IsValid() { HostAccess.Read(); return Valid; }
    }
    public class ElementStackSimple : UnityEngine.Behaviour
    {
        private UnityEngine.UI.Image artwork;
        private TMPro.TextMeshProUGUI text;
        private UnityEngine.GameObject stackBadge;
        private TMPro.TextMeshProUGUI stackCountText;
        private SecretHistories.Entities.Element _element;
        private int _quantity;
        public void Bind(UnityEngine.UI.Image image, TMPro.TextMeshProUGUI label,
            UnityEngine.GameObject badge, TMPro.TextMeshProUGUI count,
            SecretHistories.Entities.Element element, int quantity)
        { artwork = image; text = label; stackBadge = badge; stackCountText = count; _element = element; _quantity = quantity; }
        public object[] InspectBindings()
        { return new object[] { artwork, text, stackBadge, stackCountText, _element, _quantity }; }
    }
    public class NewGameScreenController : UnityEngine.Behaviour
    {
        public UnityEngine.UI.Toggle[] legacyButtons;
        public UnityEngine.UI.Image[] legacyArtwork;
        public UnityEngine.RectTransform elementsHolder;
        private int selectedLegacy = -1;
        public ElementStackSimple elementStackSimplePrefab;
        public CanvasGroupFader canvasFader;
        public TMPro.TextMeshProUGUI title, description, availableBecause;
        public UnityEngine.UI.Button startGameButton;
        public UnityEngine.UI.Image fadeOverlay;
        private bool canInteract;
        private List<SecretHistories.Entities.Legacy> AvailableLegaciesForEnding;
        public void Bind(List<SecretHistories.Entities.Legacy> choices, int selected, bool ready)
        { AvailableLegaciesForEnding = choices; selectedLegacy = selected; canInteract = ready; }
        public object[] InspectPrivate()
        { return new object[] { AvailableLegaciesForEnding, selectedLegacy, canInteract }; }
        private void Start() { }
    }
}

namespace SecretHistories.UI.Situations
{
    public class SituationCountdownDisplay : UnityEngine.Behaviour
    {
        private TMPro.TextMeshProUGUI countdownText;
        public void BindText(TMPro.TextMeshProUGUI value) { countdownText = value; }
        public bool HasText { get { return countdownText != null; } }
    }
}

namespace SecretHistories
{
    public interface IManifestation { }
}
namespace SecretHistories.Abstract
{
    public interface ITokenPayload { }
}
namespace SecretHistories.Entities
{
    public class Ending { }
    public class Legacy
    {
        public string Label, Description;
        public SecretHistories.Core.AspectsDictionary Effects = new SecretHistories.Core.AspectsDictionary();
        public bool Valid = true;
        public bool IsValid() { HostAccess.Read(); return Valid; }
    }
    public class Verb { public string Label = "Work"; }
    public class Recipe
    {
        public string Label = "A result";
        public string StartLabel = ".";
        public string Ending;
        public int Warmup;
        public bool Valid = true;
        public bool IsValid() { HostAccess.Read(); return Valid; }
    }
    public class Situation : SecretHistories.Abstract.ITokenPayload
    {
        public Verb Verb = new Verb();
        public Recipe CurrentRecipe;
        public Recipe FallbackRecipe;
        public Recipe LastExecutedRecipe;
        public SecretHistories.Enums.StateEnum StateIdentifier;
        public bool IsShrouded;
        public bool Defunct;
        public bool IsOpen = true;
        public float TimeRemaining;
        private SecretHistories.UI.Token token;
        public bool RejectTokenPropertyRead;
        public SecretHistories.UI.Token Token
        {
            get
            {
                HostAccess.Read();
                if (RejectTokenPropertyRead) throw new Exception("allocating Situation.Token read");
                return token;
            }
            set { token = value; }
        }
        public SecretHistories.UI.Token GetToken() { HostAccess.Read(); return token; }
        public bool Valid = true;
        public bool IsValid() { HostAccess.Read(); return Valid; }
        public void TransitionToState(SecretHistories.States.SituationState state)
        { StateIdentifier = state.Identifier; }
        public void StartRecipe(Recipe recipe) { }
        public void ExecuteCurrentRecipe() { }
    }
}
namespace SecretHistories.Enums
{
    public enum StateEnum { Unstarted, Starting, Ongoing, RequiringExecution, Halting, Complete }
}
namespace SecretHistories.States
{
    public class SituationState
    {
        public SecretHistories.Enums.StateEnum Identifier { get; set; }
    }
}
namespace SecretHistories.Manifestations
{
    public class TextManifestation : UnityEngine.Behaviour, SecretHistories.IManifestation
    {
        protected TMPro.TMP_Text textComponent;
        public void BindText(TMPro.TMP_Text value) { textComponent = value; }
    }
    public class VerbManifestation : UnityEngine.Behaviour, SecretHistories.IManifestation { }
}
namespace SecretHistories.Spheres
{
    public class Sphere : UnityEngine.Behaviour
    {
        public bool Defunct;
        public bool Shrouded;
        public bool Empty = true;
        public virtual bool ContentsHidden { get { HostAccess.Read(); return false; } }
        public bool IsEmpty() { HostAccess.Read(); return Empty; }
    }
}
namespace Assets.Scripts.Application.Spheres
{
    public class NotesSphere : SecretHistories.Spheres.Sphere
    {
        public readonly List<SecretHistories.UI.Token> Paged = new List<SecretHistories.UI.Token>();
        public int CurrentIndex { get; set; }
        public int NoteCount { get { HostAccess.Read(); return Paged.Count; } }
        public SecretHistories.UI.Token GetVisibleToken() { HostAccess.Read(); return Paged[CurrentIndex]; }
    }
}
namespace SecretHistories.UI
{
    public class GameOverScreenController : UnityEngine.Behaviour
    {
        public UnityEngine.UI.Image image;
        public TMPro.TextMeshProUGUI header, flavor;
        public UnityEngine.UI.Image blackOverlay;
        private void InitEnding(SecretHistories.Entities.Ending ending) { }
    }
    public class AbstractDominion : UnityEngine.Behaviour
    {
        private CanvasGroupFader canvasGroupFader;
        public readonly List<SecretHistories.Spheres.Sphere> SphereValues = new List<SecretHistories.Spheres.Sphere>();
        public List<SecretHistories.Spheres.Sphere> Spheres { get { HostAccess.Read(); return new List<SecretHistories.Spheres.Sphere>(SphereValues); } }
        public bool CurrentlyFullyEvoked { get { HostAccess.Read(); return canvasGroupFader != null && canvasGroupFader.IsFullyVisible(); } }
        public void BindFader(CanvasGroupFader value) { canvasGroupFader = value; }
    }
    public class SituationDominion : AbstractDominion { }
    public class ThresholdSphere : SecretHistories.Spheres.Sphere
    {
        public TMPro.TextMeshProUGUI SlotLabel;
        public bool Hidden;
        public override bool ContentsHidden { get { HostAccess.Read(); return Hidden; } }
    }
    public class SituationWindow : UnityEngine.Behaviour
    {
        public void PayloadRequestsShow(UnityEngine.Vector3 position) { }
        public void Retire() { }
        public void CloseButtonClicked() { }
        private CanvasGroupFader canvasGroupFader;
        private TMPro.TextMeshProUGUI title;
        private List<SituationDominion> Dominions = new List<SituationDominion>();
        private SecretHistories.Abstract.ITokenPayload _payload;
        public void Bind(CanvasGroupFader fader, TMPro.TextMeshProUGUI value,
            List<SituationDominion> dominions, SecretHistories.Abstract.ITokenPayload payload)
        { canvasGroupFader = fader; title = value; Dominions = dominions; _payload = payload; }
        public bool InspectPrivate()
        { return canvasGroupFader != null && title != null && Dominions != null && _payload != null; }
    }
}

public class KeybindSettingControl : SecretHistories.UI.AbstractSettingControl
{
    public TMPro.TextMeshProUGUI ActionLabel;
    public TMPro.TMP_InputField keybindingInputField;
    public string SettingName = "kbpause", Tab = "Keys";
    public bool ThrowOnIdentity;
    public override string SettingId { get { HostAccess.Read(); if (ThrowOnIdentity) throw new Exception("identity read"); return SettingName; } }
    public override string TabId { get { return Tab; } }
}

public class OptionsPanelTab : UnityEngine.Behaviour
{
    protected UnityEngine.UI.Image TabImage;
    protected TMPro.TMP_Text TabText;
    protected UnityEngine.GameObject Separator;
    protected OptionsPanel _parentOptionsPanel;
    public string TabId { get; private set; }
    public void Bind(string id, UnityEngine.UI.Image image, TMPro.TMP_Text text)
    { TabId = id; TabImage = image; TabText = text; }
    public object[] InspectBindings() { return new object[] { TabImage, TabText, Separator, _parentOptionsPanel }; }
}

public static class Watchman
{
    public static T Get<T>() { HostAccess.Read(); return Activator.CreateInstance<T>(); }
}
public class Compendium
{
    private static readonly Dictionary<string, SecretHistories.Entities.Element> Elements =
        new Dictionary<string, SecretHistories.Entities.Element> {
        { "forge", new SecretHistories.Entities.Element { Id = "forge", Label = "Forge", SortGroup = "principle", SortOrder = "2" } },
        { "lantern", new SecretHistories.Entities.Element { Id = "lantern", Label = "Lantern", SortGroup = "principle", SortOrder = "1" } },
        { "hidden.aspect", new SecretHistories.Entities.Element { Id = "hidden.aspect", IsHidden = true, ThrowOnLabelRead = true, SortGroup = "a", SortOrder = "a" } },
        { "secrethistories", new SecretHistories.Entities.Element { Id = "secrethistories", Label = "Secret Histories" } },
        { "health", new SecretHistories.Entities.Element { Id = "health", Label = "Health" } },
        { "fatigue", new SecretHistories.Entities.Element { Id = "fatigue", Label = "Fatigue" } },
        { "passion", new SecretHistories.Entities.Element { Id = "passion", Label = "Passion" } },
        { "exhausted.passion", new SecretHistories.Entities.Element { Id = "exhausted.passion", Label = "Exhausted Passion" } },
        { "reason", new SecretHistories.Entities.Element { Id = "reason", Label = "Reason" } },
        { "concentration", new SecretHistories.Entities.Element { Id = "concentration", Label = "Concentration" } },
        { "funds", new SecretHistories.Entities.Element { Id = "funds", Label = "Funds" } }
    };
    public void Add(SecretHistories.Entities.Element element) { Elements[element.Id] = element; }
    public bool EntityExists<T>(string id) { return Elements.ContainsKey(id); }
    public T GetEntityById<T>(string id) where T : class
    {
        SecretHistories.Entities.Element element;
        return (Elements.TryGetValue(id, out element) ? element : new SecretHistories.Entities.Element { Valid = false }) as T;
    }
}
namespace SecretHistories.Core
{
    public class AspectsDictionary : Dictionary<string, int>
    {
        public AspectsDictionary() { }
        public AspectsDictionary(Dictionary<string, int> values) : base(values) { }
        public int AspectValue(string id) { int value; return TryGetValue(id, out value) ? value : 0; }
        public void DivideByQuantity(int quantity)
        {
            foreach (string id in new List<string>(Keys)) this[id] /= quantity;
        }
    }
}
namespace SecretHistories.Logic
{
    public class Timeshadow
    {
        private int remaining;
        public float LifetimeRemaining { get { return Math.Max(0, remaining) / 100f; } }
        public Timeshadow(float lifetime, float lifetimeRemaining, bool resaturate)
        { remaining = (int)(lifetimeRemaining * 100f); }
        public void SpendTime(float interval) { remaining -= (int)(interval * 100f); }
    }
}
namespace SecretHistories.Entities
{
    public class Element
    {
        private string label;
        public string DecayTo;
        public bool Decays;
        public string Id, SortGroup = "groupzzz", SortOrder = "zzz";
        public bool IsHidden, Valid = true, ThrowOnLabelRead;
        public string Label
        {
            get { HostAccess.Read(); if (ThrowOnLabelRead) throw new Exception("hidden aspect label read"); return label; }
            set { label = value; }
        }
        public bool IsValid() { HostAccess.Read(); return Valid; }
        public string GetSortGroup() { HostAccess.Read(); return SortGroup; }
        public string GetSortOrder() { HostAccess.Read(); return SortOrder; }
    }
    public class StatusBarElementSpec
    {
        public readonly List<string> Ids = new List<string>();
        public readonly List<string> Format = new List<string>();
        public readonly List<string> Styles = new List<string>();
    }
    public class AspectsInContext
    {
        public SecretHistories.Core.AspectsDictionary AspectsExtant { get; private set; }
        public AspectsInContext(SecretHistories.Core.AspectsDictionary aspects) { AspectsExtant = aspects; }
    }
}

public class StatusBarElementCount : UnityEngine.Behaviour
{
    public UnityEngine.UI.Image ElementImage;
    public TMPro.TextMeshProUGUI ElementCount;
    private SecretHistories.Entities.StatusBarElementSpec _spec;
    public void Bind(SecretHistories.Entities.StatusBarElementSpec spec, TMPro.TextMeshProUGUI count)
    { _spec = spec; ElementCount = count; }
    public void SetCount(SecretHistories.Entities.AspectsInContext aspectsInContext)
    {
        if (_spec == null) return;
        var text = "";
        for (int i = 0; i < _spec.Ids.Count; ++i)
        {
            int value = aspectsInContext.AspectsExtant.AspectValue(_spec.Ids[i]);
            string format = _spec.Format[i];
            if (_spec.Styles[i] == "hide_0" && value == 0) format = "";
            else if (_spec.Styles[i] == "colour_red_0" && value == 0) format = "<color=red>" + format + "</color>";
            text += format.Replace("{value}", value.ToString());
        }
        ElementCount.text = text;
    }
    public bool InspectSpec() { return _spec != null; }
}

namespace SecretHistories.Enums.UI
{
    public class StackButton : UnityEngine.Behaviour { public void StackCards() { } }
}

public class OptionsPanel : UnityEngine.Behaviour
{
    protected UnityEngine.GameObject OverlayWindow = new UnityEngine.GameObject();
    public bool Visible;
    public bool IsVisible() { HostAccess.Read(); return Visible; }
}
namespace SecretHistories.Infrastructure
{
    using UnityEngine.UI;
    using SecretHistories.UI;
    public class MenuScreenController : UnityEngine.Behaviour
    {
        public Button newGameButton, continueGameButton, purgeButton, modsButton, languageButton;
        public CanvasGroupFader modal, purgeConfirm, credits, settings, languageMenu, achievementsMenu, versionNews, modsPanel, startDLCLegacyConfirmPanel;
        public OptionsPanel optionsPanel;
        private bool canTakeInput = true;
        private CanvasGroupFader currentOverlay;
        private NotificationWindow menuNotifier;
        public void BindNotification(NotificationWindow value) { menuNotifier = value; }
        public void SetOverlay(CanvasGroupFader value) { currentOverlay = value; }
        public bool InspectPrivate() { return canTakeInput && currentOverlay == null && menuNotifier != null; }
        private void UpdateAndShowMenu() { }
        private void OnDestroy() { }
    }
}

namespace UnityEngine.Events { public enum UnityEventCallState { Off, EditorAndRuntime, RuntimeOnly } }

namespace SecretHistories.Assets.Scripts.Application.UI
{
    public class HasHintPanel : UnityEngine.Behaviour { public string Hint, UI_LOC; }
}
public class LanguageManager
{
    public static readonly Dictionary<string, string> Labels = new Dictionary<string, string>();
    public string Get(string key) { string text; return Labels.TryGetValue(key, out text) ? text : null; }
}

namespace SecretHistories.Services
{
    public class StageHand { private void CleanUpSceneContents() { } }
}
