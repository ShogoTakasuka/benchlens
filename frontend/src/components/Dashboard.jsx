import React, { useEffect, useState } from 'react';
import { useLang } from '../constants/lang';
import { codedErrorMessage } from '../constants/apiMessages';
import { matchesCategory, categoryDisplayName } from '../utils/categories';

var STRINGS = {
    en: {
        myExperiments: 'My Experiments',
        logout: 'Logout',
        hideFilters: 'Hide Filters',
        showFilters: 'Show Filters',
        owner: 'Owner',
        ownerAll: 'All (viewable)',
        ownerSelf: 'My experiments only',
        tag: 'Tag',
        allTags: 'All tags',
        category: 'Category',
        allCategories: 'All categories',
        fetchLimit: function(n) { return 'Fetch Limit (loaded: ' + n + ')'; },
        reload: 'Reload',
        applyFilters: 'Apply Filters',
        clear: 'Clear',
        loading: 'Loading...',
        loadError: 'Failed to load experiments',
        noExperiments: 'No experiments found.',
        idLabel: function(id) { return 'ID: ' + id; }
    },
    ja: {
        myExperiments: '自分の実験',
        logout: 'ログアウト',
        hideFilters: 'フィルターを隠す',
        showFilters: 'フィルターを表示',
        owner: '所有者',
        ownerAll: 'すべて（閲覧可能）',
        ownerSelf: '自分の実験のみ',
        tag: 'タグ',
        allTags: 'すべてのタグ',
        category: 'カテゴリー',
        allCategories: 'すべてのカテゴリー',
        fetchLimit: function(n) { return '取得件数（読み込み済み: ' + n + '）'; },
        reload: '再読み込み',
        applyFilters: 'フィルターを適用',
        clear: 'クリア',
        loading: '読み込み中...',
        loadError: '実験の読み込みに失敗しました',
        noExperiments: '実験が見つかりません。',
        idLabel: function(id) { return 'ID: ' + id; }
    }
};

function Dashboard(props) {
    var lang = useLang();
    var t = STRINGS[lang] || STRINGS.en;

    var api = props.api;
    var onSelectExperiment = props.onSelectExperiment;
    var onLogout = props.onLogout;

    // All experiments (unfiltered)
    var allExperimentsState = useState([]);
    var allExperiments = allExperimentsState[0];
    var setAllExperiments = allExperimentsState[1];

    // Filtered experiments for display
    var experimentsState = useState([]);
    var experiments = experimentsState[0];
    var setExperiments = experimentsState[1];

    var loadingState = useState(true);
    var loading = loadingState[0];
    var setLoading = loadingState[1];

    var errorState = useState(null);
    var error = errorState[0];
    var setError = errorState[1];

    // Current user info
    var currentUserState = useState(null);
    var currentUser = currentUserState[0];
    var setCurrentUser = currentUserState[1];

    // Filter states
    var ownerFilterState = useState('all');
    var ownerFilter = ownerFilterState[0];
    var setOwnerFilter = ownerFilterState[1];

    var tagsState = useState([]);
    var tags = tagsState[0];
    var setTags = tagsState[1];

    var categoriesState = useState([]);
    var categories = categoriesState[0];
    var setCategories = categoriesState[1];

    var selectedTagState = useState('');
    var selectedTag = selectedTagState[0];
    var setSelectedTag = selectedTagState[1];

    var selectedCategoryState = useState('');
    var selectedCategory = selectedCategoryState[0];
    var setSelectedCategory = selectedCategoryState[1];


    var showFiltersState = useState(false);
    var showFilters = showFiltersState[0];
    var setShowFilters = showFiltersState[1];

    // Fetch limit state
    var fetchLimitState = useState(100);
    var fetchLimit = fetchLimitState[0];
    var setFetchLimit = fetchLimitState[1];

    useEffect(function() {
        loadFiltersAndExperiments(fetchLimit);
    }, []);

    function loadFiltersAndExperiments(limit) {
        setLoading(true);
        setError(null);
        var actualLimit = limit || fetchLimit;
        // Load tags, categories, current user, and experiments
        Promise.all([
            api.getTags().catch(function() { return []; }),
            api.getCategories().catch(function() { return []; }),
            api.getCurrentUser().catch(function() { return null; }),
            api.getExperiments(actualLimit, 0)
        ]).then(function(results) {
            setTags(results[0] || []);
            setCategories(results[1] || []);
            setCurrentUser(results[2]);
            var exps = results[3] || [];
            console.log('Loaded ' + exps.length + ' experiments');
            if (exps.length > 0) {
                console.log('Sample experiment keys:', Object.keys(exps[0]));
            }
            setAllExperiments(exps);
            setExperiments(exps);
            setLoading(false);
        }).catch(function(err) {
            console.error('Failed to load data:', err);
            setError(codedErrorMessage(err, lang) || t.loadError);
            setLoading(false);
        });
    }

    function handleFetchLimitChange(e) {
        var newLimit = parseInt(e.target.value, 10);
        if (newLimit > 0) {
            setFetchLimit(newLimit);
        }
    }

    function reloadWithNewLimit() {
        // Reset filters and reload
        setOwnerFilter('all');
        setSelectedTag('');
        setSelectedCategory('');
        loadFiltersAndExperiments(fetchLimit);
    }


    function applyFiltersToData(data) {
        var filtered = data.slice(); // Copy array
        
        // Debug: log first experiment structure
        if (data.length > 0) {
            console.log('Experiment structure:', JSON.stringify(data[0], null, 2));
            console.log('Current user:', currentUser);
        }
        
        // Filter by owner
        if (ownerFilter === 'self' && currentUser) {
            var userId = currentUser.userid || currentUser.id;
            console.log('Filtering by owner userId:', userId);
            filtered = filtered.filter(function(exp) {
                var match = exp.userid === userId || exp.owner_id === userId;
                return match;
            });
            console.log('After owner filter:', filtered.length, 'experiments');
        }
        
        // Filter by tag - check multiple possible field names
        if (selectedTag) {
            var tagId = parseInt(selectedTag, 10);
            // Find tag name for string matching
            var tagObj = tags.find(function(t) { return t.id === tagId; });
            var tagName = tagObj ? tagObj.tag : '';
            console.log('Filtering by tag:', tagId, tagName);
            
            filtered = filtered.filter(function(exp) {
                // Check tags array
                if (exp.tags && Array.isArray(exp.tags)) {
                    var hasTag = exp.tags.some(function(t) {
                        if (typeof t === 'string') {
                            return t.toLowerCase() === tagName.toLowerCase();
                        }
                        return t.id === tagId || t.tag_id === tagId || 
                               (t.tag && t.tag.toLowerCase() === tagName.toLowerCase());
                    });
                    if (hasTag) return true;
                }
                // Check tags_id field
                if (exp.tags_id) {
                    var tagIds = String(exp.tags_id).split(',').map(function(id) { return parseInt(id.trim(), 10); });
                    if (tagIds.indexOf(tagId) !== -1) return true;
                }
                // Check tags as string (comma-separated or single)
                if (typeof exp.tags === 'string' && tagName) {
                    var expTags = exp.tags.split(',').map(function(t) { return t.trim().toLowerCase(); });
                    if (expTags.indexOf(tagName.toLowerCase()) !== -1) return true;
                }
                return false;
            });
            console.log('After tag filter:', filtered.length, 'experiments');
        }
        
        // Filter by category ID, with legacy name matching.
        if (selectedCategory) {
            filtered = filtered.filter(function(exp) {
                return matchesCategory(exp, selectedCategory, categories);
            });
            console.log('After category filter:', filtered.length, 'experiments');
        }
        
        return filtered;
    }

    function handleOwnerChange(e) {
        setOwnerFilter(e.target.value);
    }

    function handleTagChange(e) {
        setSelectedTag(e.target.value);
    }

    function handleCategoryChange(e) {
        setSelectedCategory(e.target.value);
    }

    function applyFilters() {
        var filtered = applyFiltersToData(allExperiments);
        setExperiments(filtered);
    }

    function clearFilters() {
        setOwnerFilter('all');
        setSelectedTag('');
        setSelectedCategory('');
        setExperiments(allExperiments);
    }


    var activeFilterCount = 0;
    if (ownerFilter === 'self') activeFilterCount++;
    if (selectedTag) activeFilterCount++;
    if (selectedCategory) activeFilterCount++;


    return (
        <div className="dashboard-container" style={{ padding: '15px', backgroundColor: 'var(--color-lightest)', minHeight: '100vh' }}>
            <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '15px', padding: '15px', paddingTop: '38px', backgroundColor: 'var(--color-primary)', borderRadius: '12px' }}>
                <h2 style={{ margin: 0, color: '#fff', fontSize: '1.3em' }}>{t.myExperiments}</h2>
                {/* Surface/text pair keeps this readable on the primary header in every theme */}
                <button onClick={onLogout} style={{ padding: '8px 16px', backgroundColor: 'var(--color-white)', color: 'var(--color-dark)', border: 'none', borderRadius: '8px', fontWeight: '500' }}>{t.logout}</button>
            </header>

            <div style={{ marginBottom: '15px' }}>
                <button 
                    onClick={function() { setShowFilters(!showFilters); }} 
                    style={{ 
                        width: '100%', 
                        padding: '12px', 
                        backgroundColor: showFilters ? 'var(--color-primary)' : 'var(--color-light)', 
                        color: 'white', 
                        border: 'none', 
                        borderRadius: '8px', 
                        cursor: 'pointer',
                        display: 'flex',
                        justifyContent: 'center',
                        alignItems: 'center',
                        gap: '8px',
                        fontWeight: '500'
                    }}
                >
                    <span>{showFilters ? t.hideFilters : t.showFilters}</span>
                    {activeFilterCount > 0 && (
                        <span style={{ 
                            backgroundColor: 'var(--color-dark)', 
                            borderRadius: '50%', 
                            padding: '2px 8px', 
                            fontSize: '12px' 
                        }}>
                            {activeFilterCount}
                        </span>
                    )}
                </button>
            </div>

            {showFilters && (
                <div style={{ 
                    marginBottom: '15px', 
                    padding: '15px', 
                    backgroundColor: 'var(--color-white)', 
                    borderRadius: '12px', 
                    border: '2px solid var(--color-light)' 
                }}>
                    <div style={{ marginBottom: '12px' }}>
                        <label style={{ display: 'block', fontWeight: '600', marginBottom: '5px', fontSize: '14px', color: 'var(--color-dark)' }}>{t.owner}</label>
                        <select 
                            value={ownerFilter} 
                            onChange={handleOwnerChange}
                            style={{ width: '100%', padding: '10px', borderRadius: '8px', border: '2px solid var(--color-light)', fontSize: '16px', color: 'var(--color-dark)', backgroundColor: 'var(--color-white)' }}
                        >
                            <option value="all">{t.ownerAll}</option>
                            <option value="self">{t.ownerSelf}</option>
                        </select>
                    </div>

                    {tags.length > 0 && (
                        <div style={{ marginBottom: '12px' }}>
                            <label style={{ display: 'block', fontWeight: '600', marginBottom: '5px', fontSize: '14px', color: 'var(--color-dark)' }}>{t.tag}</label>
                            <select 
                                value={selectedTag} 
                                onChange={handleTagChange}
                                style={{ width: '100%', padding: '10px', borderRadius: '8px', border: '2px solid var(--color-light)', fontSize: '16px', color: 'var(--color-dark)', backgroundColor: 'var(--color-white)' }}
                            >
                                <option value="">{t.allTags}</option>
                                {tags.map(function(tag) {
                                    return <option key={tag.id} value={tag.id}>{tag.tag}</option>;
                                })}
                            </select>
                        </div>
                    )}

                    {categories.length > 0 && (
                        <div style={{ marginBottom: '12px' }}>
                            <label style={{ display: 'block', fontWeight: '600', marginBottom: '5px', fontSize: '14px', color: 'var(--color-dark)' }}>{t.category}</label>
                            <select 
                                value={selectedCategory} 
                                onChange={handleCategoryChange}
                                style={{ width: '100%', padding: '10px', borderRadius: '8px', border: '2px solid var(--color-light)', fontSize: '16px', color: 'var(--color-dark)', backgroundColor: 'var(--color-white)' }}
                            >
                                <option value="">{t.allCategories}</option>
                                {categories.map(function(cat) {
                                    return <option key={cat.id} value={cat.id}>{cat.title}</option>;
                                })}
                            </select>
                        </div>
                    )}

                    <div style={{ marginBottom: '12px' }}>
                        <label style={{ display: 'block', fontWeight: '600', marginBottom: '5px', fontSize: '14px', color: 'var(--color-dark)' }}>
                            {t.fetchLimit(allExperiments.length)}
                        </label>
                        <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
                            <select 
                                value={fetchLimit} 
                                onChange={handleFetchLimitChange}
                                style={{ flex: 1, padding: '10px', borderRadius: '8px', border: '2px solid var(--color-light)', fontSize: '16px', color: 'var(--color-dark)', backgroundColor: 'var(--color-white)' }}
                            >
                                <option value="50">50</option>
                                <option value="100">100</option>
                                <option value="200">200</option>
                                <option value="500">500</option>
                                <option value="1000">1000</option>
                            </select>
                            <button 
                                onClick={reloadWithNewLimit}
                                disabled={loading}
                                style={{ 
                                    padding: '10px 20px', 
                                    backgroundColor: 'var(--color-dark)', 
                                    color: 'white', 
                                    border: 'none', 
                                    borderRadius: '8px', 
                                    cursor: loading ? 'not-allowed' : 'pointer',
                                    fontSize: '14px',
                                    fontWeight: '500',
                                    opacity: loading ? 0.6 : 1
                                }}
                            >
                                {t.reload}
                            </button>
                        </div>
                    </div>

                    <div style={{ display: 'flex', gap: '10px' }}>
                        <button 
                            onClick={applyFilters}
                            style={{ 
                                flex: 1, 
                                padding: '12px', 
                                backgroundColor: 'var(--color-primary)', 
                                color: 'white', 
                                border: 'none', 
                                borderRadius: '8px', 
                                cursor: 'pointer',
                                fontSize: '14px',
                                fontWeight: '600'
                            }}
                        >
                            {t.applyFilters}
                        </button>
                        <button 
                            onClick={clearFilters}
                            style={{ 
                                flex: 1, 
                                padding: '12px', 
                                backgroundColor: 'var(--color-light)', 
                                color: 'white', 
                                border: 'none', 
                                borderRadius: '8px', 
                                cursor: 'pointer',
                                fontSize: '14px',
                                fontWeight: '500'
                            }}
                        >
                            {t.clear}
                        </button>
                    </div>
                </div>
            )}

            {loading && <div style={{ textAlign: 'center', padding: '20px', color: 'var(--color-primary)' }}>{t.loading}</div>}
            {error && (
                <div style={{ color: 'var(--color-danger)', padding: '10px', backgroundColor: 'var(--color-white)', borderRadius: '8px', marginBottom: '10px' }}>
                    <div role="alert">{error}</div>
                    {!showFilters && <button type="button" onClick={reloadWithNewLimit}>{t.reload}</button>}
                </div>
            )}

            <div className="experiment-list" style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                {!loading && !error && experiments.length === 0 && (
                    <div style={{ textAlign: 'center', color: 'var(--color-primary)', padding: '20px', backgroundColor: 'var(--color-white)', borderRadius: '12px' }}>
                        {t.noExperiments}
                    </div>
                )}
                {experiments.map(function(exp) {
                    var categoryName = categoryDisplayName(exp, categories);
                    return (
                        <div
                            key={exp.id}
                            onClick={function() { onSelectExperiment(exp); }}
                            style={{
                                padding: '15px',
                                border: '2px solid var(--color-light)',
                                borderRadius: '12px',
                                cursor: 'pointer',
                                backgroundColor: 'var(--color-white)',
                                transition: 'all 0.2s ease'
                            }}
                        >
                            <div style={{ fontWeight: '600', color: 'var(--color-primary)', fontSize: '0.9em' }}>{exp.date}</div>
                            <div style={{ fontSize: '1.1em', margin: '5px 0', color: 'var(--color-dark)', fontWeight: '500' }}>{exp.title}</div>
                            <div style={{ color: 'var(--color-light)', fontSize: '0.85em' }}>{t.idLabel(exp.id)}</div>
                            {categoryName && (
                                <div style={{ 
                                    display: 'inline-block', 
                                    marginTop: '8px', 
                                    padding: '4px 10px', 
                                    backgroundColor: 'var(--color-lightest)', 
                                    borderRadius: '6px', 
                                    fontSize: '0.8em',
                                    color: 'var(--color-primary)',
                                    fontWeight: '500'
                                }}>
                                    {categoryName}
                                </div>
                            )}
                        </div>
                    );
                })}
            </div>
        </div>
    );
}

export default Dashboard;
