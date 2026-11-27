using System.Collections.Generic;

// The smallest stand-ins for the native ownership path used by
// BlazonCasteLists.cs.  Their members mirror these installed/decompiled types:
//
//   QudSubtypeModuleCategoryWindow.prefabComponent (HorizontalScroller,
//       actually a HorizontalScrollerScroller for this window)
//   HorizontalScrollerScroller.scrollContext and selectionClones
//   HorizontalScrollerScroller.MakeContextFor (selected root ScrollChildContext
//       proxies to the selected CategoryIconScroller child context)
//   CategoryIconScroller.scroller
//   CategoryIcons.Title and Choices
//
// These stubs prove the behavior of the production resolver, not compatibility
// with the game assemblies.  tools/qud/Blazon.Qud.csproj supplies that proof.

namespace XRL.UI.Framework
{
    public class NavigationContext
    {
        public bool Active;

        public virtual bool IsActive()
        {
            return Active;
        }
    }

    public class ScrollChildContext : NavigationContext
    {
        public NavigationContext proxyTo;
    }

    public class FrameworkDataElement
    {
        public string Id;
        public string Description;
    }

    public class ChoiceWithColorIcon : FrameworkDataElement
    {
        public string Title;
    }

    public class CategoryIcons : FrameworkDataElement
    {
        public string Title;
        public List<ChoiceWithColorIcon> Choices;
    }

    public class FrameworkScrollContext : NavigationContext
    {
        public List<FrameworkDataElement> data = new List<FrameworkDataElement>();
        public List<NavigationContext> contexts = new List<NavigationContext>();
        public int selectedPosition;

        public NavigationContext GetContextAt(int index)
        {
            return index < 0 || index >= contexts.Count ? null : contexts[index];
        }
    }

    public interface IFrameworkControl
    {
    }

    public class FrameworkScroller
    {
        public FrameworkScrollContext scrollContext = new FrameworkScrollContext();
    }

    public class HorizontalScroller : FrameworkScroller
    {
    }

    public class HorizontalScrollerScroller : HorizontalScroller
    {
        public List<FrameworkUnityScrollChild> selectionClones =
            new List<FrameworkUnityScrollChild>();
    }

    public class FrameworkUnityScrollChild
    {
        public IFrameworkControl FrameworkControl;
    }

    public class CategoryIconScroller : IFrameworkControl
    {
        public FrameworkScroller scroller;
    }
}

namespace XRL.CharacterBuilds.Qud.UI
{
    using XRL.UI.Framework;

    public class QudSubtypeModuleCategoryWindow
    {
        // The native inherited property is statically HorizontalScroller and
        // dynamically HorizontalScrollerScroller for the category window.
        public HorizontalScroller prefabComponent;
    }
}
