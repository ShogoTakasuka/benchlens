function categoryId(value) {
    if (typeof value === 'string' && /^\d+$/.test(value.trim())) {
        value = Number(value.trim());
    }
    return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function findCategory(categories, id) {
    if (id === null || !Array.isArray(categories)) return null;
    return categories.find(function (category) {
        return category && !Array.isArray(category) && categoryId(category.id) === id;
    }) || null;
}

export function matchesCategory(exp, selectedCategory, categories) {
    if (!exp || typeof exp !== 'object' || Array.isArray(exp)) return false;
    var id = categoryId(selectedCategory);
    if (id === null) return false;
    if (categoryId(exp.category) === id) return true;

    // Keep legacy category name matching without matching status names.
    var category = findCategory(categories, id);
    if (!category || typeof category.title !== 'string' || !category.title) return false;
    var name = category.title.toLowerCase();
    return [exp.category_title, exp.category].some(function (value) {
        return typeof value === 'string' && value.toLowerCase() === name;
    });
}

export function categoryDisplayName(exp, categories) {
    if (!exp || typeof exp !== 'object' || Array.isArray(exp)) return '';
    if (typeof exp.category_title === 'string' && exp.category_title) return exp.category_title;
    var category = findCategory(categories, categoryId(exp.category));
    return category && typeof category.title === 'string' ? category.title : '';
}
