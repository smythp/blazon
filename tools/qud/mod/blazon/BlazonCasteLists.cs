using System;
using XRL.CharacterBuilds.Qud.UI;
using XRL.UI.Framework;

namespace Blazon
{
    /// <summary>
    /// Resolves the one leaf list owned by the True Kin caste selector.
    /// QudSubtypeModuleCategoryWindow's HorizontalScrollerScroller contains
    /// CategoryIcons rows, and each instantiated row owns a second
    /// FrameworkScroller for that arcology's castes.  Only the child reached
    /// by the selected root row is a semantic caste list.
    ///
    /// This deliberately never calls GetPrefabForIndex: observation must not
    /// instantiate native controls.  The clone, the root proxy, and every
    /// typed row must already agree by reference, which also keeps a child
    /// that is midway through CategoryIconScroller.setData silent until its
    /// native data has settled.
    /// </summary>
    public static class BlazonCasteLists
    {
        public static bool TryResolve(QudSubtypeModuleCategoryWindow window,
            FrameworkScroller candidate, out CategoryIcons category,
            out int selected)
        {
            category = null;
            selected = -1;
            if (window == null || candidate == null)
            {
                return false;
            }

            HorizontalScrollerScroller root =
                window.prefabComponent as HorizontalScrollerScroller;
            if (root == null || root.scrollContext == null
                || !root.scrollContext.IsActive()
                || root.scrollContext.data == null
                || root.selectionClones == null)
            {
                return false;
            }
            int categoryIndex = root.scrollContext.selectedPosition;
            if (categoryIndex < 0
                || categoryIndex >= root.scrollContext.data.Count
                || categoryIndex >= root.selectionClones.Count)
            {
                return false;
            }

            CategoryIcons selectedCategory =
                root.scrollContext.data[categoryIndex] as CategoryIcons;
            FrameworkUnityScrollChild selectedClone =
                root.selectionClones[categoryIndex];
            CategoryIconScroller selectedControl = selectedClone == null
                ? null
                : selectedClone.FrameworkControl as CategoryIconScroller;
            FrameworkScroller child = selectedControl == null
                ? null
                : selectedControl.scroller;
            ScrollChildContext rootRow =
                root.scrollContext.GetContextAt(categoryIndex) as ScrollChildContext;
            if (selectedCategory == null || selectedCategory.Choices == null
                || selectedCategory.Choices.Count == 0
                || child == null || !ReferenceEquals(candidate, child)
                || child.scrollContext == null || !child.scrollContext.IsActive()
                || rootRow == null
                || !ReferenceEquals(rootRow.proxyTo, child.scrollContext)
                || child.scrollContext.data == null
                || child.scrollContext.data.Count != selectedCategory.Choices.Count)
            {
                return false;
            }

            // CategoryIconScroller.setData copies CategoryIcons.Choices into
            // the child's list.  Exact element identity proves that this is
            // the selected category's completed copy, not a same-sized stale
            // child from a prior root selection or rebuild.
            for (int index = 0; index < selectedCategory.Choices.Count; index++)
            {
                if (!ReferenceEquals(child.scrollContext.data[index],
                    selectedCategory.Choices[index]))
                {
                    return false;
                }
            }

            int childIndex = child.scrollContext.selectedPosition;
            if (childIndex < 0 || childIndex >= child.scrollContext.data.Count)
            {
                return false;
            }
            category = selectedCategory;
            selected = childIndex;
            return true;
        }
    }
}
