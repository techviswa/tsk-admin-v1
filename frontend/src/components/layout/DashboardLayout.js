import { useState, createContext, useContext, useEffect, useCallback, useRef, Suspense } from 'react';
import { Outlet, Link, useLocation, useNavigate } from 'react-router-dom';
import PageErrorBoundary from '@/components/PageErrorBoundary';
import { useAuth } from '@/contexts/AuthContext';
import { isPlatformStaff, hasPlatformPermission, PLATFORM_ROLE_LABELS } from '@/lib/permissions';
import api from '@/lib/api';
import DevelopmentEnvironment from '@/components/DevelopmentEnvironment';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, DropdownMenuSeparator } from '@/components/ui/dropdown-menu';
import { Sheet, SheetContent, SheetTrigger } from '@/components/ui/sheet';
import { ScrollArea } from '@/components/ui/scroll-area';
import { ChevronDown, ChevronRight, LogOut, Menu, Search, Shield } from 'lucide-react';
import { CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from '@/components/ui/command';
import { NAV_GROUPS, ALL_NAV_ITEMS, groupForPath, matchesSearch } from '@/lib/navigation';
import Brand, { BrandMark } from '@/components/Brand';
import { planLabel } from '@/lib/wording';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { enabledModuleSet, isModuleEnabled as hasModule } from '@/lib/moduleAccess';

const OPEN_GROUPS_KEY = 'admincore.navGroups';
const BusinessContext = createContext(null);
export function useBusiness() { return useContext(BusinessContext); }

// Fields that change what a page shows or allows. Sync timestamps are left out on purpose.
const BUSINESS_KEY_FIELDS = ['id', 'name', 'type', 'status', 'plan', 'owner_id', 'pos_external_id', 'pos_tenant_id', 'pos_synced', 'pos_provisioning_status', 'fulfillment_modes'];
export const businessKey = (business) => JSON.stringify(BUSINESS_KEY_FIELDS.map(field => business?.[field] ?? null));
export const sameBusinessList = (a, b) => Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((item, index) => businessKey(item) === businessKey(b[index]));

export default function DashboardLayout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [businesses, setBusinesses] = useState([]);
  const [businessesLoaded, setBusinessesLoaded] = useState(false);
  const [selectedBusiness, setSelectedBusiness] = useState(null);
  const [businessModules, setBusinessModules] = useState([]);
  const [posResources, setPosResources] = useState(null);
  const [modulesLoading, setModulesLoading] = useState(false);
  const moduleRequest = useRef(0);
  const [mobileOpen, setMobileOpen] = useState(false);
  const moduleSet = enabledModuleSet(businessModules);

  const lastBusinessFetch = useRef(0);
  const fetchBusinesses = useCallback(async () => {
    lastBusinessFetch.current = Date.now();
    try {
      const { data } = await api.get('/businesses');
      setBusinesses(current => (sameBusinessList(current, data) ? current : data));
      setBusinessesLoaded(true);
      setSelectedBusiness(current => {
        const wantedId = current?.id || localStorage.getItem('selectedBusinessId');
        if (!wantedId) return null;
        const refreshed = data.find(business => business.id === wantedId);
        if (!refreshed) { localStorage.removeItem('selectedBusinessId'); return null; }
        // Keep the same object unless something that matters changed, so pages do not reload
        // every time the POS sync stamps a new time on the business record.
        return current && businessKey(current) === businessKey(refreshed) ? current : refreshed;
      });
    } catch (err) {
      console.error('Failed to fetch businesses', err);
    }
  }, []);

  useEffect(() => {
    fetchBusinesses();
    const refresh = () => {
      if (document.visibilityState !== 'hidden' && Date.now() - lastBusinessFetch.current > 60000) fetchBusinesses();
    };
    const timer = window.setInterval(refresh, 300000);
    window.addEventListener('focus', refresh);
    return () => { window.clearInterval(timer); window.removeEventListener('focus', refresh); };
  }, [fetchBusinesses]);

  const fetchBusinessModules = useCallback(async () => {
    const requestId = ++moduleRequest.current;
    if (!selectedBusiness?.id) {
      setBusinessModules([]);
      setPosResources(null);
      setModulesLoading(false);
      return;
    }
    setModulesLoading(true);
    try {
      const [modules, resources] = await Promise.allSettled([
        api.get(`/modules/business/${selectedBusiness.id}`),
        api.get('/pos-admin/resources', { params: { business_id: selectedBusiness.id } }),
      ]);
      if (requestId === moduleRequest.current) {
        setBusinessModules(modules.status === 'fulfilled' ? modules.value.data || [] : []);
        setPosResources(new Set(resources.status === 'fulfilled' ? (resources.value.data || []).map(row => row.key) : []));
      }
    } catch {
      if (requestId === moduleRequest.current) { setBusinessModules([]); setPosResources(new Set()); }
    } finally {
      if (requestId === moduleRequest.current) setModulesLoading(false);
    }
  }, [selectedBusiness]);

  useEffect(() => {
    fetchBusinessModules();
  }, [fetchBusinessModules]);

  const selectBusiness = (biz) => {
    moduleRequest.current += 1;
    setBusinessModules([]);
    setPosResources(new Set());
    setModulesLoading(Boolean(biz));
    setSelectedBusiness(biz);
    if (biz?.id) localStorage.setItem('selectedBusinessId', biz.id);
    else localStorage.removeItem('selectedBusinessId');
  };

  const handleLogout = async () => {
    await logout();
    navigate('/login');
  };

  const moduleEnabled = (moduleSlug) => !selectedBusiness || modulesLoading || isPlatformStaff(user) || hasModule(moduleSet, moduleSlug);
  const navEnabled = item => (!item.permission || hasPlatformPermission(user, item.permission)) && moduleEnabled(item.moduleSlug) && (!item.path?.startsWith('/pos-admin/') || posResources === null || posResources.has(item.path.split('/').pop()));
  const staff = isPlatformStaff(user);
  const visibleGroups = NAV_GROUPS
    .map(group => ({ ...group, label: group.id === 'customers' && !staff ? 'My account & plan' : group.label, items: group.items.filter(navEnabled) }))
    .filter(group => group.items.length > 0);
  const activeGroup = groupForPath(location.pathname);
  const [openGroups, setOpenGroups] = useState(() => {
    try { return JSON.parse(localStorage.getItem(OPEN_GROUPS_KEY)) || { home: true }; } catch { return { home: true }; }
  });
  const [filter, setFilter] = useState('');
  const [paletteOpen, setPaletteOpen] = useState(false);

  useEffect(() => {
    if (activeGroup) setOpenGroups(current => (current[activeGroup] ? current : { ...current, [activeGroup]: true }));
  }, [activeGroup]);
  useEffect(() => { localStorage.setItem(OPEN_GROUPS_KEY, JSON.stringify(openGroups)); }, [openGroups]);
  useEffect(() => {
    const onKey = (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); setPaletteOpen(open => !open); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  useEffect(() => {
    const item = [...ALL_NAV_ITEMS].sort((a, b) => b.path.length - a.path.length)
      .find(entry => location.pathname === entry.path || (entry.path !== '/' && location.pathname.startsWith(`${entry.path}/`)));
    const page = item?.label === 'Overview' ? (selectedBusiness?.name || 'Overview') : item?.label;
    document.title = page ? `${page} · Taskoora Admin` : 'Taskoora Admin';
  }, [location.pathname, selectedBusiness]);

  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  useEffect(() => {
    let pendingG = 0;
    const targets = { h: '/', b: '/businesses', n: '/new-business', s: '/subscriptions', p: '/change-plan', f: '/business-control', c: '/pos-checkup', a: '/audit-logs' };
    const onKey = (event) => {
      const typing = event.target.closest?.('input, textarea, select, [contenteditable="true"], [role="dialog"]');
      if (typing || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.key === '?') { event.preventDefault(); setShortcutsOpen(true); return; }
      if (event.key === '/') { event.preventDefault(); setPaletteOpen(true); return; }
      if (event.key === 'g') { pendingG = Date.now(); return; }
      if (pendingG && Date.now() - pendingG < 1200 && targets[event.key]) { event.preventDefault(); navigate(targets[event.key]); }
      pendingG = 0;
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [navigate]);

  const goTo = (path) => { setPaletteOpen(false); setMobileOpen(false); setFilter(''); navigate(path); };
  const isActive = (path) => location.pathname === path || (path !== '/' && location.pathname.startsWith(`${path}/`));
  const filtering = filter.trim().length > 0;

  const NavLink = ({ item }) => {
    const Icon = item.icon;
    const active = isActive(item.path);
    return (
      <Link
        to={item.path}
        onClick={() => { setMobileOpen(false); setFilter(''); }}
        aria-current={active ? 'page' : undefined}
        data-testid={`nav-${item.label.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')}`}
        className={`flex items-center gap-3 px-3 py-1.5 rounded-md text-sm transition-colors ${
          active ? 'bg-white text-zinc-950 font-medium shadow-sm border border-zinc-200/60' : 'text-zinc-600 hover:bg-white/70 hover:text-zinc-900'
        }`}
      >
        <Icon className={`h-4 w-4 shrink-0 ${active ? 'text-blue-600' : 'text-zinc-400'}`} />
        <span className="truncate">{item.label}</span>
      </Link>
    );
  };

  const navContent = (
    <div className="flex-1 flex flex-col min-h-0">
      <div className="px-3 pt-3 pb-2">
        <div className="relative">
          <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-zinc-400" />
          <input
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="Find a page…"
            aria-label="Find a page"
            data-testid="nav-filter"
            className="w-full h-8 rounded-md border border-zinc-200 bg-white pl-8 pr-12 text-sm placeholder:text-zinc-400 focus:outline-none focus:ring-2 focus:ring-blue-500/30"
          />
          <kbd className="absolute right-2 top-1/2 -translate-y-1/2 hidden md:inline text-xs text-zinc-400 border border-zinc-200 rounded px-1">Ctrl K</kbd>
        </div>
      </div>
      <ScrollArea className="flex-1">
        <nav className="px-3 pb-4 space-y-1" aria-label="Main">
          {visibleGroups.map(group => {
            const items = filtering ? group.items.filter(item => matchesSearch({ ...item, groupLabel: group.label }, filter)) : group.items;
            if (items.length === 0) return null;
            const open = filtering || group.id === 'home' || openGroups[group.id];
            return (
              <div key={group.id} data-testid={`nav-group-${group.id}`}>
                {group.id !== 'home' && (
                  <button
                    type="button"
                    onClick={() => setOpenGroups(current => ({ ...current, [group.id]: !current[group.id] }))}
                    aria-expanded={Boolean(open)}
                    className="w-full flex items-center justify-between px-3 pt-4 pb-1.5 text-xs font-semibold uppercase tracking-widest text-zinc-400 hover:text-zinc-600"
                  >
                    <span>{group.label}</span>
                    {!filtering && (open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />)}
                  </button>
                )}
                {open && <div className="space-y-0.5">{items.map(item => <NavLink key={item.path} item={item} />)}</div>}
              </div>
            );
          })}
          {filtering && visibleGroups.every(group => !group.items.some(item => matchesSearch({ ...item, groupLabel: group.label }, filter))) && (
            <p className="px-3 py-6 text-sm text-zinc-500">No page matches "{filter}".</p>
          )}
        </nav>
      </ScrollArea>
    </div>
  );

  return (
    <BusinessContext.Provider value={{ businesses, businessesLoaded, selectedBusiness, selectBusiness, clearBusiness: () => selectBusiness(null), refreshBusinesses: fetchBusinesses, businessModules, refreshBusinessModules: fetchBusinessModules, modulesLoading, moduleSet, isModuleEnabled: moduleEnabled }}>
      <div className="min-h-screen bg-[#F4F4F5]">
        <CommandDialog open={paletteOpen} onOpenChange={setPaletteOpen}>
          <CommandInput placeholder="Go to… (try “payroll”, “gst”, “trial”)" />
          <CommandList>
            <CommandEmpty>No page found.</CommandEmpty>
            {visibleGroups.map(group => (
              <CommandGroup key={group.id} heading={group.label}>
                {group.items.map(item => {
                  const Icon = item.icon;
                  return (
                    <CommandItem key={item.path} value={`${item.label} ${group.label} ${item.keywords || ''}`} onSelect={() => goTo(item.path)}>
                      <Icon className="mr-2 h-4 w-4 text-zinc-500" />{item.label}
                    </CommandItem>
                  );
                })}
              </CommandGroup>
            ))}
          </CommandList>
        </CommandDialog>

        <Dialog open={shortcutsOpen} onOpenChange={setShortcutsOpen}>
          <DialogContent className="max-w-md" data-testid="shortcuts-dialog">
            <DialogHeader><DialogTitle>Keyboard shortcuts</DialogTitle></DialogHeader>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
              {[['Ctrl K  or  /', 'Search pages'], ['?', 'Show this list'], ['g  h', 'Home'], ['g  b', 'Businesses'], ['g  n', 'Add a restaurant'],
                ['g  s', 'Subscriptions'], ['g  p', 'Change a plan'], ['g  f', 'Features & limits'], ['g  c', 'POS check-up'], ['g  a', 'Activity log']].map(([keys, label]) => (
                <div key={keys} className="contents"><dt><kbd className="rounded border border-zinc-200 bg-zinc-50 px-1.5 py-0.5 font-mono text-xs">{keys}</kbd></dt><dd className="text-zinc-700">{label}</dd></div>
              ))}
            </dl>
            <p className="text-xs text-zinc-500">Press g, then the letter.</p>
          </DialogContent>
        </Dialog>

        {/* Top Navigation */}
        <header className="h-14 fixed top-0 w-full bg-white/90 backdrop-blur-lg border-b border-zinc-200 z-50 flex items-center px-4 md:px-6" data-testid="top-nav">
          <Sheet open={mobileOpen} onOpenChange={setMobileOpen}>
            <SheetTrigger asChild>
              <Button variant="ghost" size="icon" className="md:hidden mr-1 h-10 w-10 shrink-0" data-testid="mobile-menu-btn" aria-label="Open menu">
                <Menu className="h-5 w-5" />
              </Button>
            </SheetTrigger>
            <SheetContent side="left" className="w-64 p-0 bg-[#FAFAFA]">
              <div className="h-14 flex items-center px-5 border-b border-zinc-200">
                <Brand />
              </div>
              {navContent}
            </SheetContent>
          </Sheet>

          <Link to="/" className="flex shrink-0 items-center mr-2 md:mr-4 md:w-56" data-testid="platform-logo" aria-label="Taskoora Admin home">
            <Brand className="hidden sm:flex" /><span className="sm:hidden"><BrandMark size={28} /></span>
          </Link>

          {businesses.length > 0 && (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="outline" className="min-w-0 flex-1 sm:flex-none justify-start gap-2 h-10 sm:h-8 text-sm border-zinc-200 shadow-sm" data-testid="business-switcher">
                  <div className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: selectedBusiness?.branding?.primary_color || '#0055FF' }} />
                  <span className="min-w-0 flex-1 truncate text-left sm:max-w-[200px]">{selectedBusiness?.name || 'All restaurants'}</span>
                  <ChevronDown className="h-3 w-3 opacity-40 shrink-0" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="w-64 border-zinc-200 shadow-lg">
                <div className="px-2 py-1.5">
                  <p className="text-xs font-semibold uppercase tracking-widest text-zinc-400">Choose a restaurant</p>
                </div>
                <DropdownMenuItem onClick={() => selectBusiness(null)} className={!selectedBusiness ? 'bg-blue-50' : ''}>
                  <div className="flex items-center gap-2.5 flex-1">
                    <div className="w-2.5 h-2.5 rounded-full shrink-0 bg-zinc-300" />
                    <div className="flex-1 min-w-0">
                      <p className="text-sm font-medium truncate">All restaurants</p>
                      <p className="text-xs text-zinc-400">See everything across Taskoora</p>
                    </div>
                  </div>
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                {businesses.map(biz => (
                  <DropdownMenuItem
                    key={biz.id}
                    onClick={() => selectBusiness(biz)}
                    data-testid={`business-option-${biz.slug}`}
                    className={selectedBusiness?.id === biz.id ? 'bg-blue-50' : ''}
                  >
                    <div className="flex items-center gap-2.5 flex-1">
                      <div className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: biz.branding?.primary_color || '#0055FF' }} />
                      <div className="flex-1 min-w-0">
                        <p className="text-sm font-medium truncate">{biz.name}</p>
                        <p className="text-xs text-zinc-400 capitalize">{biz.type}</p>
                      </div>
                      <Badge variant="outline" className="text-xs shrink-0">{planLabel(biz.plan)}</Badge>
                    </div>
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          )}

          <div className="hidden sm:block flex-1" />
          <Button variant="ghost" size="icon" onClick={() => setPaletteOpen(true)} className="md:hidden h-10 w-10 shrink-0 ml-1" aria-label="Search pages"><Search className="h-5 w-5" /></Button>
          <Button variant="outline" onClick={() => setPaletteOpen(true)} className="hidden md:flex h-8 mr-2 gap-2 text-sm text-zinc-500 border-zinc-200 w-56 justify-start" data-testid="open-search">
            <Search className="h-3.5 w-3.5" />Search pages…<kbd className="ml-auto text-xs border border-zinc-200 rounded px-1">Ctrl K</kbd>
          </Button>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" className="shrink-0 gap-2 h-10 sm:h-8 px-2 text-sm" data-testid="user-menu" aria-label="Account menu">
                <div className="w-6 h-6 rounded-full bg-blue-600 flex items-center justify-center">
                  <span className="text-xs font-semibold text-white">{user?.name?.[0]?.toUpperCase() || 'U'}</span>
                </div>
                <span className="hidden sm:inline text-zinc-700 font-medium">{user?.name}</span>
                <ChevronDown className="hidden sm:block h-3 w-3 opacity-40" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-56 border-zinc-200 shadow-lg">
              <div className="px-3 py-2">
                <p className="text-sm font-medium text-zinc-900">{user?.name}</p>
                <p className="text-xs text-zinc-500">{user?.email}</p>
                <Badge className="mt-1.5 text-xs bg-blue-50 text-blue-700 border-blue-100 hover:bg-blue-50">{PLATFORM_ROLE_LABELS[user?.role] || user?.role?.replace(/_/g, ' ')}</Badge>
              </div>
              <DropdownMenuSeparator />
              <DropdownMenuItem onClick={() => navigate('/security')} data-testid="security-link">
                <Shield className="h-4 w-4 mr-2" />
                Password & sign-in security
              </DropdownMenuItem>
              <DropdownMenuItem onClick={handleLogout} data-testid="logout-btn" className="text-red-600 focus:text-red-600">
                <LogOut className="h-4 w-4 mr-2" />
                Sign Out
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </header>

        {/* Desktop Sidebar */}
        <aside className="fixed left-0 top-14 w-64 h-[calc(100vh-3.5rem)] bg-[#FAFAFA] border-r border-zinc-200 hidden md:flex flex-col" data-testid="sidebar">
          {navContent}
          <div className="p-4 border-t border-zinc-200">
            <button type="button" onClick={() => setShortcutsOpen(true)} className="text-xs text-zinc-400 hover:text-zinc-600">Keyboard shortcuts <kbd className="ml-1 rounded border border-zinc-200 px-1">?</kbd></button>
          </div>
        </aside>

        {/* Main Content */}
        <main className="pt-14 md:pl-64 min-h-screen">
          <div className="max-w-7xl mx-auto p-4 md:p-8 space-y-8">
            <DevelopmentEnvironment />
            {selectedBusiness?.pos_connection_state === 'setup_required' && <div role="alert" className="rounded border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">This business's link to the POS needs attention. Everything already copied is safe, but automatic updates are paused. <Link to="/pos-checkup" className="underline font-medium">Run the POS check-up</Link></div>}
            <Suspense fallback={<div className="min-h-[50vh] flex items-center justify-center" role="status" aria-label="Loading page"><div className="w-8 h-8 border-2 border-blue-600 border-t-transparent rounded-full animate-spin" /></div>}><PageErrorBoundary resetKey={`${location.pathname}|${selectedBusiness?.id || 'platform'}`}><Outlet key={selectedBusiness?.id || 'platform'} /></PageErrorBoundary></Suspense>
          </div>
        </main>
      </div>
    </BusinessContext.Provider>
  );
}
